"""
Data validation and quality checks (TO-BE step 2): flag missing, stale,
conflicting or low-confidence records.
"""

from dataclasses import dataclass

from django.db.models import Q
from django.utils import timezone

from ..models import Cargo, TerminalStatus, TruckAppointment, Vessel


@dataclass
class Issue:
    kind: str  # missing | stale | conflict
    entity: str
    ref: str
    message: str


REQUIRED_FIELDS = {
    Vessel: ["vessel_ref", "name", "planned_arrival", "eta", "shipping_agent"],
    Cargo: ["container_id", "vessel", "consignee"],
    TruckAppointment: ["reference", "truck_plate", "haulier", "window_start", "window_end"],
    TerminalStatus: ["observed_at"],
}


def _is_blank(value):
    return value is None or value == ""


def _check_missing(obj, label, ref):
    missing = [f for f in REQUIRED_FIELDS[type(obj)] if _is_blank(getattr(obj, f))]
    if missing:
        return [Issue("missing", label, ref, f"Missing: {', '.join(missing)}")]
    return []


def vessel_issues(v, now):
    issues = _check_missing(v, "Vessel", v.vessel_ref)
    if v.status in (Vessel.Status.SCHEDULED, Vessel.Status.APPROACHING) and v.eta and v.eta < now - timezone.timedelta(hours=2):
        issues.append(Issue("conflict", "Vessel", v.vessel_ref, "ETA has passed but vessel is not recorded as arrived."))
    if v.ata and v.status == Vessel.Status.SCHEDULED:
        issues.append(Issue("conflict", "Vessel", v.vessel_ref, "Has ATA but status is still 'scheduled'."))
    if v.status != Vessel.Status.DEPARTED and v.is_stale(now):
        issues.append(Issue("stale", "Vessel", v.vessel_ref, f"Not updated since {timezone.localtime(v.last_updated):%d %b %H:%M}."))
    return issues


def cargo_issues(c, now):
    issues = _check_missing(c, "Cargo", c.container_id)
    if c.readiness == Cargo.Readiness.EXITED and not c.exited_at:
        issues.append(Issue("conflict", "Cargo", c.container_id, "Marked exited but no exit timestamp."))
    if c.exited_at and c.readiness != Cargo.Readiness.EXITED:
        issues.append(Issue("conflict", "Cargo", c.container_id, "Has exit timestamp but readiness is not 'exited'."))
    if c.readiness == Cargo.Readiness.EXITED and c.clearance != Cargo.Clearance.RELEASED:
        issues.append(Issue("conflict", "Cargo", c.container_id, "Exited terminal without a recorded release."))
    if c.readiness != Cargo.Readiness.EXITED and c.is_stale(now):
        issues.append(Issue("stale", "Cargo", c.container_id, f"Status not updated since {timezone.localtime(c.last_updated):%d %b %H:%M}."))
    return issues


def appointment_issues(a, now):
    issues = _check_missing(a, "Appointment", a.reference)
    if a.window_end and a.window_start and a.window_end <= a.window_start:
        issues.append(Issue("conflict", "Appointment", a.reference, "Window end is not after window start."))
    if a.gate_in_at and a.arrived_at and a.gate_in_at < a.arrived_at:
        issues.append(Issue("conflict", "Appointment", a.reference, "Gate-in recorded before arrival."))
    if a.gate_out_at and a.gate_in_at and a.gate_out_at < a.gate_in_at:
        issues.append(Issue("conflict", "Appointment", a.reference, "Gate-out recorded before gate-in."))
    if a.status == TruckAppointment.Status.COMPLETED and not a.gate_out_at:
        issues.append(Issue("conflict", "Appointment", a.reference, "Completed but no gate-out timestamp."))
    if a.status in TruckAppointment.ACTIVE_STATUSES and a.window_end and a.window_end < now:
        issues.append(Issue("stale", "Appointment", a.reference, "Window has passed but status is still open."))
    return issues


def terminal_status_issues(terminal, now):
    status = terminal.latest_status()
    if status is None:
        return [Issue("missing", "Terminal", terminal.code, "No terminal status observation recorded.")]
    if status.is_stale(now):
        return [Issue("stale", "Terminal", terminal.code,
                      f"Latest gate/yard observation is from {timezone.localtime(status.observed_at):%d %b %H:%M}.")]
    return []


def assess(terminal, now=None):
    """Run every check for one terminal and return a summary dict."""
    now = now or timezone.now()
    horizon = now + timezone.timedelta(days=3)
    lookback = now - timezone.timedelta(days=2)

    vessels = Vessel.objects.filter(terminal=terminal).select_related("source")
    cargo = Cargo.objects.filter(terminal=terminal).filter(
        Q(exited_at__isnull=True) | Q(exited_at__gte=lookback)
    ).select_related("source", "vessel")
    appts = TruckAppointment.objects.filter(
        terminal=terminal, window_start__gte=lookback, window_start__lte=horizon
    ).select_related("source")

    issues = terminal_status_issues(terminal, now)
    counts = {}
    for label, qs, fn in (
        ("vessels", vessels, vessel_issues),
        ("cargo", cargo, cargo_issues),
        ("appointments", appts, appointment_issues),
    ):
        total = flagged = 0
        for obj in qs:
            found = fn(obj, now)
            total += 1
            if found:
                flagged += 1
                issues.extend(found)
        counts[label] = {"total": total, "flagged": flagged}

    total_records = sum(c["total"] for c in counts.values())
    record_issues = [i for i in issues if i.entity != "Terminal"]
    stale_refs = {(i.entity, i.ref) for i in record_issues if i.kind == "stale"}
    incomplete_refs = {(i.entity, i.ref) for i in record_issues if i.kind == "missing"}
    return {
        "issues": issues,
        "counts": counts,
        "total_records": total_records,
        "freshness_pct": _pct(total_records - len(stale_refs), total_records),
        "completeness_pct": _pct(total_records - len(incomplete_refs), total_records),
        "by_kind": {k: sum(1 for i in issues if i.kind == k) for k in ("missing", "stale", "conflict")},
        "status_stale": any(i.entity == "Terminal" for i in issues),
    }


def _pct(part, whole):
    return round(100 * part / whole, 1) if whole else None
