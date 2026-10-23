"""
KPIs and measurement plan (report section 10). Each KPI is computed from
recorded event timestamps only; nothing is estimated or illustrative.
"""

from collections import defaultdict
from datetime import datetime, time, timedelta

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_date

from ..models import Cargo, Recommendation, RiskForecast, TruckAppointment
from . import quality

CONGESTION_EVENT_UTILISATION = 0.90  # an observed window at/above this counts as "congested"


def percentile(values, p):
    if not values:
        return None
    values = sorted(values)
    k = (len(values) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (k - lo)


def duration_stats(minutes):
    return {
        "n": len(minutes),
        "median": _r(percentile(minutes, 50)),
        "p90": _r(percentile(minutes, 90)),
    }


def _r(x, nd=1):
    return round(x, nd) if x is not None else None


def _minutes(delta):
    return delta.total_seconds() / 60


def truck_metrics(terminal, start, end):
    appts = TruckAppointment.objects.filter(
        terminal=terminal, arrived_at__gte=start, arrived_at__lt=end
    ).only("arrived_at", "gate_in_at", "gate_out_at")
    turnaround, wait = [], []
    for a in appts:
        if a.gate_out_at:
            turnaround.append(_minutes(a.gate_out_at - a.arrived_at))
        if a.gate_in_at:
            wait.append(_minutes(a.gate_in_at - a.arrived_at))
    return duration_stats(turnaround), duration_stats(wait)


def evacuation_metrics(terminal, start, end):
    cargo = Cargo.objects.filter(
        terminal=terminal, exited_at__gte=start, exited_at__lt=end, ready_at__isnull=False
    ).only("ready_at", "exited_at")
    hours = [(c.exited_at - c.ready_at).total_seconds() / 3600 for c in cargo if c.exited_at >= c.ready_at]
    return duration_stats(hours)


def adoption_metrics(terminal, start, end):
    decided = Recommendation.objects.filter(terminal=terminal, decided_at__gte=start, decided_at__lt=end)
    counts = defaultdict(int)
    for status in decided.values_list("status", flat=True):
        counts[status] += 1
    total = sum(counts.values())
    adopted = counts[Recommendation.Status.ACCEPTED] + counts[Recommendation.Status.EDITED]
    return {
        "decided": total,
        "accepted": counts[Recommendation.Status.ACCEPTED],
        "edited": counts[Recommendation.Status.EDITED],
        "rejected": counts[Recommendation.Status.REJECTED],
        "adoption_pct": _r(100 * adopted / total) if total else None,
    }


def forecast_quality(terminal, start, end, now=None):
    """
    Compare each ended window's pre-window forecast (the latest one generated
    at or before window start) with observed truck arrivals.
    """
    now = now or timezone.now()
    forecasts = RiskForecast.objects.filter(
        terminal=terminal, window_start__gte=start, window_end__lte=min(end, now)
    ).order_by("window_start", "-generated_at")

    chosen = {}
    for f in forecasts:
        if f.generated_at <= f.window_start and f.window_start not in chosen:
            chosen[f.window_start] = f

    rows, errors = [], []
    tp = fp = fn = 0
    for ws, f in sorted(chosen.items()):
        actual = TruckAppointment.objects.filter(
            terminal=terminal, arrived_at__gte=f.window_start, arrived_at__lt=f.window_end
        ).count()
        actual_util = actual / f.capacity if f.capacity else 0
        predicted = f.risk_level in (RiskForecast.Level.HIGH, RiskForecast.Level.CRITICAL)
        observed = actual_util >= CONGESTION_EVENT_UTILISATION
        tp += predicted and observed
        fp += predicted and not observed
        fn += observed and not predicted
        errors.append(abs(actual - f.expected_arrivals))
        rows.append({"forecast": f, "actual": actual, "actual_util_pct": round(actual_util * 100),
                     "predicted": predicted, "observed": observed,
                     "in_range": f.expected_low <= actual <= f.expected_high})
    n = len(rows)
    return {
        "windows": n,
        "mae": _r(sum(errors) / n) if n else None,
        "in_range_pct": _r(100 * sum(r["in_range"] for r in rows) / n) if n else None,
        "precision_pct": _r(100 * tp / (tp + fp)) if (tp + fp) else None,
        "recall_pct": _r(100 * tp / (tp + fn)) if (tp + fn) else None,
        "congested_windows": tp + fn,
        "rows": rows[-12:],
    }


def period_kpis(terminal, start, end):
    turnaround, wait = truck_metrics(terminal, start, end)
    return {
        "start": start,
        "end": end,
        "turnaround": turnaround,
        "queue_wait": wait,
        "evacuation": evacuation_metrics(terminal, start, end),
        "adoption": adoption_metrics(terminal, start, end),
        "forecast": forecast_quality(terminal, start, end),
    }


def _day_start(d):
    return timezone.make_aware(datetime.combine(d, time.min))


def resolve_pilot_start(value=None):
    value = value or settings.PODSS["PILOT_START"]
    d = parse_date(value) if value else None
    return _day_start(d) if d else None


def kpi_report(terminal, pilot_start=None, lookback_days=30, now=None):
    """Baseline vs pilot when a pilot start date is set; otherwise one period."""
    now = now or timezone.now()
    earliest = now - timedelta(days=lookback_days)
    if pilot_start and earliest < pilot_start < now:
        periods = [
            ("Baseline", period_kpis(terminal, earliest, pilot_start)),
            ("Pilot", period_kpis(terminal, pilot_start, now)),
        ]
    else:
        periods = [(f"Last {lookback_days} days", period_kpis(terminal, earliest, now))]
    return {"periods": periods, "data_quality": quality.assess(terminal, now), "pilot_start": pilot_start}
