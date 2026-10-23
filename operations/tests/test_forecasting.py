from datetime import timedelta

from django.test import TestCase, override_settings
from django.utils import timezone

from operations.models import RiskForecast
from operations.services import forecasting

from . import factories as f

PODSS = {
    "WINDOW_HOURS": 4, "HORIZON_HOURS": 8, "TARGET_UTILISATION": 0.85, "DEFAULT_SHOW_RATE": 0.9,
    "MIN_HISTORY_FOR_RATE": 50, "SHADOW_MODE": False, "PILOT_START": "", "STALE_FACTOR": 1.5,
}


@override_settings(PODSS=PODSS)
class ClassifyTests(TestCase):
    def test_thresholds(self):
        self.assertEqual(forecasting.classify(0.5, 50), RiskForecast.Level.LOW)
        self.assertEqual(forecasting.classify(0.8, 50), RiskForecast.Level.MEDIUM)
        self.assertEqual(forecasting.classify(1.0, 50), RiskForecast.Level.HIGH)
        self.assertEqual(forecasting.classify(1.2, 50), RiskForecast.Level.CRITICAL)

    def test_yard_pressure_raises_one_level(self):
        self.assertEqual(forecasting.classify(0.5, 95), RiskForecast.Level.MEDIUM)
        self.assertEqual(forecasting.classify(1.2, 95), RiskForecast.Level.CRITICAL)

    def test_windows_align_to_clock(self):
        now = timezone.localtime(timezone.now()).replace(hour=10, minute=30)
        starts = forecasting.window_starts(now, 4, 8)
        self.assertEqual([s.hour for s in starts], [8, 12, 16])


@override_settings(PODSS=PODSS)
class RunForecastTests(TestCase):
    def setUp(self):
        self.src = f.source()
        self.t = f.terminal()  # 2 lanes x 10/h = 20 trucks/h, 80 per 4h window
        local = timezone.localtime(timezone.now())
        self.now = local.replace(hour=9, minute=0, second=0, microsecond=0)
        self.peak = self.now.replace(hour=12)

    def test_capacity_and_utilisation(self):
        f.status(self.t, self.src, observed_at=self.now - timedelta(minutes=5))
        for _ in range(100):
            f.appointment(self.t, self.src, self.peak)
        fcs = forecasting.run_forecast(self.t, now=self.now, with_recommendations=False)
        peak = next(x for x in fcs if x.window_start == self.peak)
        self.assertEqual(peak.scheduled_appointments, 100)
        self.assertAlmostEqual(peak.expected_arrivals, 90.0)  # default 90% show-up rate
        self.assertAlmostEqual(peak.capacity, 80.0)
        self.assertEqual(peak.risk_level, RiskForecast.Level.CRITICAL)
        self.assertIn("100 trucks scheduled", peak.rationale)
        self.assertEqual(peak.inputs["show_rate_basis"], "default")
        self.assertLessEqual(peak.expected_low, peak.expected_arrivals)
        self.assertGreaterEqual(peak.expected_high, peak.expected_arrivals)

    def test_closed_lane_and_equipment_reduce_capacity(self):
        f.status(self.t, self.src, observed_at=self.now - timedelta(minutes=5), gate_lanes_open=1, equipment_available=5)
        fcs = forecasting.run_forecast(self.t, now=self.now, with_recommendations=False)
        peak = next(x for x in fcs if x.window_start == self.peak)
        self.assertAlmostEqual(peak.capacity, 1 * 10 * 4 * 0.5)

    def test_stale_status_lowers_confidence_and_drops_queue(self):
        f.status(self.t, self.src, observed_at=self.now - timedelta(hours=5), gate_queue_trucks=30)
        fcs = forecasting.run_forecast(self.t, now=self.now, with_recommendations=False)
        self.assertTrue(all(x.confidence == RiskForecast.Confidence.LOW for x in fcs))
        self.assertEqual(fcs[0].inputs["queue_carryover"], 0)

    def test_not_ready_cargo_is_counted(self):
        f.status(self.t, self.src, observed_at=self.now)
        f.appointment(self.t, self.src, self.peak, f.cargo(self.t, self.src, collectable=False))
        f.appointment(self.t, self.src, self.peak, f.cargo(self.t, self.src, collectable=True))
        fcs = forecasting.run_forecast(self.t, now=self.now, with_recommendations=False)
        self.assertEqual(next(x for x in fcs if x.window_start == self.peak).not_ready_count, 1)

    def test_cancelled_and_arrived_trucks_are_excluded(self):
        f.status(self.t, self.src, observed_at=self.now)
        f.appointment(self.t, self.src, self.peak, status="cancelled")
        f.appointment(self.t, self.src, self.now, arrived_at=self.now - timedelta(minutes=10), status="arrived")
        f.appointment(self.t, self.src, self.peak)
        fcs = forecasting.run_forecast(self.t, now=self.now, with_recommendations=False)
        self.assertEqual(sum(x.scheduled_appointments for x in fcs), 1)

    def test_historical_show_rate_used_when_enough_history(self):
        past = self.now - timedelta(days=1)
        for i in range(60):
            if i < 45:
                f.appointment(self.t, self.src, past, status="completed", arrived_at=past)
            else:
                f.appointment(self.t, self.src, past, status="no_show")
        rate, n, basis = forecasting.show_rate(self.t, self.now)
        self.assertEqual((n, basis), (60, "historical"))
        self.assertAlmostEqual(rate, 0.75)
