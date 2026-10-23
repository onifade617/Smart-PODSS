"""
Transparent rule-based congestion risk score (report sections 7-8).

The report asks for an *evaluated baseline forecast or transparent rule-based
risk score if data is insufficient*. This module implements the latter:

    expected arrivals = scheduled appointments x show-up rate (+ current queue
                        carried into the first window)
    capacity          = open gate lanes x trucks per lane-hour x hours
                        x share of handling equipment available
    utilisation       = expected arrivals / capacity

Every number used is stored on the forecast (`inputs`) so an operator or
auditor can reproduce it. No ML model is claimed.
"""

import math
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from ..models import Recommendation, RiskForecast, TerminalStatus, TruckAppointment
from . import audit

METHOD = "rule_based_v1"

LEVEL_THRESHOLDS = [  # (upper bound of utilisation, level)
    (0.75, RiskForecast.Level.LOW),
    (0.90, RiskForecast.Level.MEDIUM),
    (1.05, RiskForecast.Level.HIGH),
]
LEVEL_ORDER = [RiskForecast.Level.LOW, RiskForecast.Level.MEDIUM, RiskForecast.Level.HIGH, RiskForecast.Level.CRITICAL]
YARD_PRESSURE_PCT = 90  # yard occupancy above this slows handling: raise risk one level


def cfg(key):
    return settings.PODSS[key]


def window_starts(now, window_hours, horizon_hours):
    """Windows aligned to local clock multiples of `window_hours` (e.g. 00, 04, 08...)."""
    local = timezone.localtime(now)
    start = local.replace(minute=0, second=0, microsecond=0)
    start -= timedelta(hours=start.hour % window_hours)
    count = math.ceil((local + timedelta(hours=horizon_hours) - start) / timedelta(hours=window_hours))
    return [start + timedelta(hours=window_hours * i) for i in range(count)]


def show_rate(terminal, now):
    """Share of past appointments where the truck actually turned up."""
    past = TruckAppointment.objects.filter(terminal=terminal, window_end__lt=now).exclude(
        status=TruckAppointment.Status.CANCELLED
    )
    no_show = past.filter(status=TruckAppointment.Status.NO_SHOW).count()
    showed = past.filter(arrived_at__isnull=False, arrived_at__lt=now).count()
    total = showed + no_show
    if total < cfg("MIN_HISTORY_FOR_RATE"):
        return cfg("DEFAULT_SHOW_RATE"), total, "default"
    return showed / total, total, "historical"


def status_as_of(terminal, now):
    return TerminalStatus.objects.filter(terminal=terminal, observed_at__lte=now).select_related("source").first()


def classify(utilisation, yard_pct):
    level = RiskForecast.Level.CRITICAL
    for bound, lvl in LEVEL_THRESHOLDS:
        if utilisation < bound:
            level = lvl
            break
    if yard_pct is not None and yard_pct >= YARD_PRESSURE_PCT:
        level = LEVEL_ORDER[min(LEVEL_ORDER.index(level) + 1, len(LEVEL_ORDER) - 1)]
    return level


def expected_in_window(terminal, start, end, now):
    """Appointments in the window whose truck has not yet arrived as of `now`."""
    from django.db.models import Q

    return (
        TruckAppointment.objects.filter(terminal=terminal, window_start__gte=start, window_start__lt=end)
        .exclude(status=TruckAppointment.Status.CANCELLED)
        .filter(Q(arrived_at__isnull=True) | Q(arrived_at__gte=now))
        .select_related("cargo")
    )


def _confidence(status_ok, rate_basis, history_n, index):
    if not status_ok or rate_basis == "default":
        return RiskForecast.Confidence.LOW
    if history_n >= 200 and index <= 2:
        return RiskForecast.Confidence.HIGH
    return RiskForecast.Confidence.MEDIUM


@transaction.atomic
def run_forecast(terminal, now=None, user=None, with_recommendations=True):
    """Create one RiskForecast per window over the horizon. Returns the list."""
    now = now or timezone.now()
    wh, hh = cfg("WINDOW_HOURS"), cfg("HORIZON_HOURS")
    status = status_as_of(terminal, now)
    status_ok = status is not None and not status.is_stale(now)
    rate, history_n, rate_basis = show_rate(terminal, now)

    lanes = status.gate_lanes_open if status else terminal.gate_lanes
    equip_factor = 1.0
    if status and terminal.handling_equipment_total:
        equip_factor = min(1.0, status.equipment_available / terminal.handling_equipment_total)
    yard_pct = status.yard_occupancy_pct if status else None
    queue = status.gate_queue_trucks if status_ok else 0

    forecasts = []
    for index, start in enumerate(window_starts(now, wh, hh)):
        end = start + timedelta(hours=wh)
        hours = (end - max(start, now)).total_seconds() / 3600
        appts = list(expected_in_window(terminal, start, end, now))
        scheduled = len(appts)
        carry = queue if index == 0 else 0

        expected = scheduled * rate + carry
        sd = math.sqrt(scheduled * rate * (1 - rate))
        rate_band = scheduled * 0.1 if rate_basis == "default" else 0
        low = max(0.0, expected - 1.96 * sd - rate_band)
        high = expected + 1.96 * sd + rate_band
        capacity = max(lanes * terminal.trucks_per_lane_hour * hours * equip_factor, 0.1)
        utilisation = expected / capacity
        not_ready = sum(1 for a in appts if a.cargo_id and not a.cargo.is_collectable)
        level = classify(utilisation, yard_pct)

        parts = [
            f"{scheduled} trucks scheduled x {rate:.0%} {'assumed' if rate_basis == 'default' else 'historical'} show-up rate",
        ]
        if carry:
            parts.append(f"+ {carry} trucks already queuing at the gate")
        parts.append(
            f"= {expected:.0f} expected (range {low:.0f}-{high:.0f}) against capacity {capacity:.0f} "
            f"({lanes} lanes x {terminal.trucks_per_lane_hour}/h x {hours:.1f}h x {equip_factor:.0%} equipment available)"
        )
        parts.append(f"Utilisation {utilisation:.0%} -> {level} risk.")
        if yard_pct is not None and yard_pct >= YARD_PRESSURE_PCT:
            parts.append(f"Risk raised one level: yard occupancy {yard_pct:.0f}% exceeds {YARD_PRESSURE_PCT}%.")
        if not_ready:
            parts.append(f"{not_ready} booked trucks are for cargo not yet ready/released.")
        if not status_ok:
            parts.append("Terminal status is stale or missing: confidence lowered.")

        forecasts.append(
            RiskForecast.objects.create(
                terminal=terminal,
                generated_at=now,
                window_start=start,
                window_end=end,
                method=METHOD,
                scheduled_appointments=scheduled,
                expected_arrivals=round(expected, 2),
                expected_low=round(low, 2),
                expected_high=round(high, 2),
                capacity=round(capacity, 2),
                utilisation=round(utilisation, 4),
                not_ready_count=not_ready,
                risk_level=level,
                confidence=_confidence(status_ok, rate_basis, history_n, index),
                rationale=" ".join(parts),
                inputs={
                    "show_rate": round(rate, 4),
                    "show_rate_basis": rate_basis,
                    "history_sample": history_n,
                    "queue_carryover": carry,
                    "lanes_open": lanes,
                    "trucks_per_lane_hour": terminal.trucks_per_lane_hour,
                    "hours_in_window": round(hours, 2),
                    "equipment_factor": round(equip_factor, 3),
                    "yard_occupancy_pct": yard_pct,
                    "status_observed_at": status.observed_at.isoformat() if status else None,
                    "status_fresh": status_ok,
                },
            )
        )

    if with_recommendations:
        from . import recommendations

        Recommendation.objects.filter(terminal=terminal, status=Recommendation.Status.PENDING).update(
            status=Recommendation.Status.SUPERSEDED
        )
        recommendations.generate(terminal, forecasts, now)

    audit.record(
        "forecast.run",
        user=user,
        obj=terminal,
        method=METHOD,
        as_of=now.isoformat(),
        windows=len(forecasts),
        high_or_critical=sum(f.risk_level in ("high", "critical") for f in forecasts),
    )
    return forecasts


def latest_forecasts(terminal, now=None):
    """Most recent forecast run for windows that have not yet ended."""
    now = now or timezone.now()
    last = RiskForecast.objects.filter(terminal=terminal).order_by("-generated_at").first()
    if not last:
        return []
    return list(
        RiskForecast.objects.filter(terminal=terminal, generated_at=last.generated_at, window_end__gt=now)
        .order_by("window_start")
    )
