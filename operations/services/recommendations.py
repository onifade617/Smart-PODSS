"""
Decision logic (TO-BE steps 5-7): turn high/critical risk windows into ranked,
explainable actions, and record the operator's accept / edit / reject decision.

The rules are deliberately transparent:
  1. Trucks booked for cargo that is not yet ready or released should not join
     the peak; re-time them to a later, less-loaded window.
  2. Booked trucks for ready, normal-priority cargo may be shifted to an
     adjacent window with spare capacity until the peak falls to the target
     utilisation. High/critical priority cargo and dispatched trucks are never moved.
  3. Any overload left after 1-2 is escalated as a capacity constraint.

Recommendations are advisory. Nothing changes until an authorized operator
approves, and in shadow mode decisions are logged without being applied.
"""

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ..models import Cargo, Recommendation, RiskForecast, TruckAppointment
from . import audit
from .forecasting import expected_in_window

MIN_LEAD_TIME = timedelta(hours=1)  # never move a truck into a slot starting sooner than this


class DecisionError(Exception):
    pass


def _fmt(dt):
    return timezone.localtime(dt).strftime("%a %d %b %H:%M")


def _change(appt, delta, reason):
    return {
        "appointment_id": appt.pk,
        "reference": appt.reference,
        "truck_plate": appt.truck_plate,
        "container_id": appt.cargo.container_id if appt.cargo_id else "",
        "from_start": appt.window_start.isoformat(),
        "from_end": appt.window_end.isoformat(),
        "to_start": (appt.window_start + delta).isoformat(),
        "to_end": (appt.window_end + delta).isoformat(),
        "reason": reason,
    }


class _Plan:
    """Running view of expected load per window while recommendations are built."""

    def __init__(self, forecasts, target):
        self.forecasts = forecasts
        self.load = {f.pk: f.expected_arrivals for f in forecasts}
        self.target = target

    def util(self, f):
        return self.load[f.pk] / f.capacity

    def has_room(self, f, rate):
        return (self.load[f.pk] + rate) / f.capacity <= self.target

    def move(self, src, dst, rate):
        self.load[src.pk] -= rate
        self.load[dst.pk] += rate


def generate(terminal, forecasts, now):
    target = settings.PODSS["TARGET_UTILISATION"]
    plan = _Plan(forecasts, target)
    created = []
    moved = set()

    for i, f in enumerate(forecasts):
        if f.risk_level not in (RiskForecast.Level.HIGH, RiskForecast.Level.CRITICAL):
            continue
        rate = f.inputs.get("show_rate", 0.9)
        movable = [
            a for a in expected_in_window(terminal, f.window_start, f.window_end, now)
            if a.status == TruckAppointment.Status.BOOKED and a.pk not in moved
        ]
        start_util = plan.util(f)
        recs = []

        # Rule 1: trucks for cargo that cannot be collected yet.
        later = forecasts[i + 1:]
        not_ready = [a for a in movable if a.cargo_id and not a.cargo.is_collectable]
        changes = []
        for a in not_ready:
            candidates = [w for w in later if plan.has_room(w, rate)] or later
            if not candidates:
                continue
            dst = candidates[0]
            reason = (
                f"Cargo {a.cargo.container_id} is '{a.cargo.get_readiness_display()}' / "
                f"'{a.cargo.get_clearance_display()}'; truck would queue without collecting."
            )
            changes.append(_change(a, dst.window_start - f.window_start, reason))
            plan.move(f, dst, rate)
            moved.add(a.pk)
        if changes:
            relief = len(changes) * rate / f.capacity
            recs.append(Recommendation(
                action=Recommendation.Action.HOLD_NOT_READY,
                title=f"Re-time {len(changes)} truck(s) whose cargo is not yet collectable",
                rationale=(
                    f"{len(not_ready)} trucks booked for {_fmt(f.window_start)} are for cargo that is not ready "
                    f"or not released. Moving them to later windows removes about {relief:.0%} of the "
                    f"window's load and avoids wasted gate visits."
                ),
                assumptions=(
                    "Readiness and clearance statuses are current. Later windows are chosen because cargo is "
                    "not expected to be collectable sooner; PODSS does not predict or decide agency release."
                ),
                tradeoffs=(
                    "If cargo is released earlier than expected, the truck collects later than it could have. "
                    "Dispatchers should confirm the new slot with the haulier."
                ),
                score=relief + 0.05,  # small bonus: avoids an unproductive trip, not just a delay
                proposed_changes=changes,
            ))

        # Rule 2: shift ready, normal-priority bookings to neighbouring windows.
        neighbours = [w for w in (forecasts[i + 1] if i + 1 < len(forecasts) else None,
                                  forecasts[i - 1] if i > 0 else None) if w is not None]
        changes = []
        eligible = [
            a for a in movable
            if a.pk not in moved
            and a.cargo_id and a.cargo.is_collectable
            and a.cargo.priority == Cargo.Priority.NORMAL
        ]
        for a in reversed(eligible):  # take bookings from the end of the window first
            if plan.util(f) <= target:
                break
            options = [
                w for w in neighbours
                if plan.has_room(w, rate) and a.window_start + (w.window_start - f.window_start) >= now + MIN_LEAD_TIME
            ]
            if not options:
                break
            dst = min(options, key=plan.util)
            direction = "later" if dst.window_start > f.window_start else "earlier"
            changes.append(_change(a, dst.window_start - f.window_start,
                                   f"Ready, normal priority; {direction} window has spare capacity."))
            plan.move(f, dst, rate)
            moved.add(a.pk)
        if changes:
            relief = len(changes) * rate / f.capacity
            recs.append(Recommendation(
                action=Recommendation.Action.SHIFT_APPOINTMENTS,
                title=f"Shift {len(changes)} eligible appointment(s) out of the {_fmt(f.window_start)} peak",
                rationale=(
                    f"Forecast utilisation is {start_util:.0%}. Shifting {len(changes)} ready, normal-priority "
                    f"bookings to adjacent windows lowers it by about {relief:.0%} while keeping those windows "
                    f"at or below the {target:.0%} target."
                ),
                assumptions=(
                    f"Show-up rate {rate:.0%}; capacity as stated on the forecast; hauliers can accept a slot "
                    "change. High/critical priority cargo and already-dispatched trucks are not moved."
                ),
                tradeoffs="Affected hauliers lose their preferred slot; adjacent windows become busier.",
                score=relief,
                proposed_changes=changes,
            ))

        # Rule 3: escalate what is left.
        residual = plan.load[f.pk] - f.capacity * target
        if plan.util(f) > 1.0 or (not recs and residual > 0):
            lanes_open = f.inputs.get("lanes_open", terminal.gate_lanes)
            extra = []
            if lanes_open < terminal.gate_lanes:
                extra.append(f"open the remaining {terminal.gate_lanes - lanes_open} gate lane(s)")
            if f.inputs.get("equipment_factor", 1) < 1:
                extra.append("restore unavailable handling equipment")
            extra.append("assign additional gate/yard staff")
            recs.append(Recommendation(
                action=Recommendation.Action.ESCALATE_CAPACITY,
                title=f"Escalate capacity constraint for {_fmt(f.window_start)}",
                rationale=(
                    f"After the actions above, about {max(residual, 0):.0f} trucks remain above the "
                    f"{target:.0%} target (utilisation {plan.util(f):.0%}). Options: {'; '.join(extra)}."
                ),
                assumptions="Capacity can be increased by the terminal; this recommendation changes no bookings.",
                tradeoffs="Requires additional staff or equipment; decision rests with terminal management.",
                score=max(residual, 0) / f.capacity,
                proposed_changes=[],
            ))

        recs.sort(key=lambda r: r.score, reverse=True)
        for rank, r in enumerate(recs, start=1):
            r.forecast = f
            r.terminal = terminal
            r.rank = rank
            r.confidence = f.confidence
            r.created_at = now
            r.score = round(r.score, 4)
            r.save()
            created.append(r)
    return created


@transaction.atomic
def decide(rec, user, decision, reason, selected_ids=None):
    """
    Record an operator decision. `decision` is 'accept' or 'reject'.
    `selected_ids` (appointment ids) narrows the proposed changes; a subset
    means the operator edited the recommendation.
    """
    rec = Recommendation.objects.select_for_update().get(pk=rec.pk)
    if not rec.is_open:
        raise DecisionError(f"Recommendation is already {rec.get_status_display().lower()}.")
    if not reason or not reason.strip():
        raise DecisionError("A reason is required for every decision.")

    now = timezone.now()
    shadow = settings.PODSS["SHADOW_MODE"]
    applied = []

    if decision == "reject":
        rec.status = Recommendation.Status.REJECTED
    elif decision == "accept":
        changes = rec.proposed_changes
        if selected_ids is not None:
            wanted = {int(x) for x in selected_ids}
            changes = [c for c in changes if c["appointment_id"] in wanted]
            if rec.proposed_changes and not changes:
                raise DecisionError("Select at least one change, or reject the recommendation.")
        edited = len(changes) != len(rec.proposed_changes)
        rec.status = Recommendation.Status.EDITED if edited else Recommendation.Status.ACCEPTED
        for change in changes:
            applied.append(_apply_change(change, user, now, shadow))
    else:
        raise DecisionError(f"Unknown decision '{decision}'.")

    rec.decided_by = user
    rec.decided_at = now
    rec.decision_reason = reason.strip()
    rec.applied_changes = applied
    rec.shadow_mode = shadow
    rec.save()
    audit.record(
        f"recommendation.{rec.status}",
        user=user,
        obj=rec,
        reason=rec.decision_reason,
        shadow_mode=shadow,
        changes=applied,
    )
    return rec


def _apply_change(change, user, now, shadow):
    result = dict(change)
    try:
        appt = TruckAppointment.objects.select_for_update().get(pk=change["appointment_id"])
    except TruckAppointment.DoesNotExist:
        result["outcome"] = "skipped: appointment no longer exists"
        return result
    if appt.status != TruckAppointment.Status.BOOKED:
        result["outcome"] = f"skipped: status is now '{appt.get_status_display()}'"
        return result
    if appt.window_start != parse_datetime(change["from_start"]):
        result["outcome"] = "skipped: appointment was re-timed since the recommendation was made"
        return result
    if shadow:
        result["outcome"] = "shadow mode: logged, not applied"
        return result
    appt.window_start = parse_datetime(change["to_start"])
    appt.window_end = parse_datetime(change["to_end"])
    appt.last_updated = now
    appt.save(update_fields=["window_start", "window_end", "last_updated"])
    audit.record("appointment.retimed", user=user, obj=appt,
                 from_start=change["from_start"], to_start=change["to_start"])
    result["outcome"] = "applied"
    return result
