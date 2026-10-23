from datetime import timedelta

from django.test import TestCase, override_settings
from django.utils import timezone

from operations.models import AuditLog, Cargo, Recommendation, TruckAppointment
from operations.services import forecasting
from operations.services.recommendations import DecisionError, decide

from . import factories as f
from .test_forecasting import PODSS


@override_settings(PODSS=PODSS)
class RecommendationTests(TestCase):
    def setUp(self):
        self.src = f.source()
        self.t = f.terminal()  # 80 trucks per 4h window
        self.now = timezone.localtime(timezone.now()).replace(hour=9, minute=0, second=0, microsecond=0)
        self.peak = self.now.replace(hour=12)
        f.status(self.t, self.src, observed_at=self.now)
        self.not_ready = [f.appointment(self.t, self.src, self.peak, f.cargo(self.t, self.src, collectable=False))
                          for _ in range(5)]
        self.urgent = [f.appointment(self.t, self.src, self.peak,
                                     f.cargo(self.t, self.src, priority=Cargo.Priority.CRITICAL)) for _ in range(5)]
        self.dispatched = [f.appointment(self.t, self.src, self.peak, f.cargo(self.t, self.src), status="dispatched")
                           for _ in range(5)]
        self.normal = [f.appointment(self.t, self.src, self.peak, f.cargo(self.t, self.src)) for _ in range(85)]
        forecasting.run_forecast(self.t, now=self.now)
        self.planner = f.planner()

    def recs(self):
        return {r.action: r for r in Recommendation.objects.filter(status="pending")}

    def test_generates_ranked_actions_for_peak(self):
        recs = self.recs()
        self.assertIn(Recommendation.Action.HOLD_NOT_READY, recs)
        self.assertIn(Recommendation.Action.SHIFT_APPOINTMENTS, recs)
        self.assertEqual(len(recs[Recommendation.Action.HOLD_NOT_READY].proposed_changes), 5)
        ranks = sorted(r.rank for r in recs.values())
        self.assertEqual(ranks, list(range(1, len(ranks) + 1)))
        for r in recs.values():
            self.assertTrue(r.rationale and r.assumptions and r.tradeoffs)

    def test_never_moves_priority_or_dispatched_trucks(self):
        moved = {c["appointment_id"] for r in self.recs().values() for c in r.proposed_changes}
        protected = {a.pk for a in self.urgent + self.dispatched}
        self.assertFalse(moved & protected)

    def test_not_ready_trucks_move_later(self):
        for c in self.recs()[Recommendation.Action.HOLD_NOT_READY].proposed_changes:
            self.assertGreater(c["to_start"], c["from_start"])

    def test_accept_applies_changes_and_audits(self):
        rec = self.recs()[Recommendation.Action.HOLD_NOT_READY]
        decide(rec, self.planner, "accept", "Cargo still under inspection.")
        rec.refresh_from_db()
        self.assertEqual(rec.status, Recommendation.Status.ACCEPTED)
        self.assertEqual(rec.decided_by, self.planner)
        for a in self.not_ready:
            a.refresh_from_db()
            self.assertGreaterEqual(a.window_start, self.peak + timedelta(hours=4))
        self.assertTrue(all(c["outcome"] == "applied" for c in rec.applied_changes))
        self.assertTrue(AuditLog.objects.filter(action="recommendation.accepted", object_id=str(rec.pk)).exists())
        self.assertEqual(AuditLog.objects.filter(action="appointment.retimed").count(), 5)

    def test_edit_applies_only_selected(self):
        rec = self.recs()[Recommendation.Action.HOLD_NOT_READY]
        keep = rec.proposed_changes[0]["appointment_id"]
        decide(rec, self.planner, "accept", "Only one haulier agreed.", selected_ids=[str(keep)])
        rec.refresh_from_db()
        self.assertEqual(rec.status, Recommendation.Status.EDITED)
        moved = TruckAppointment.objects.filter(pk__in=[a.pk for a in self.not_ready]).exclude(window_start=self.peak)
        self.assertEqual(list(moved.values_list("pk", flat=True)), [keep])

    def test_reject_changes_nothing(self):
        rec = self.recs()[Recommendation.Action.SHIFT_APPOINTMENTS]
        decide(rec, self.planner, "reject", "Hauliers cannot rebook today.")
        rec.refresh_from_db()
        self.assertEqual(rec.status, Recommendation.Status.REJECTED)
        self.assertEqual(TruckAppointment.objects.filter(window_start=self.peak).count(), 100)

    def test_reason_is_required(self):
        rec = self.recs()[Recommendation.Action.SHIFT_APPOINTMENTS]
        with self.assertRaises(DecisionError):
            decide(rec, self.planner, "reject", "  ")

    def test_cannot_decide_twice(self):
        rec = self.recs()[Recommendation.Action.SHIFT_APPOINTMENTS]
        decide(rec, self.planner, "reject", "No.")
        with self.assertRaises(DecisionError):
            decide(rec, self.planner, "accept", "Changed my mind.")

    def test_skips_appointment_changed_since_recommendation(self):
        rec = self.recs()[Recommendation.Action.HOLD_NOT_READY]
        changed = TruckAppointment.objects.get(pk=rec.proposed_changes[0]["appointment_id"])
        changed.status = TruckAppointment.Status.DISPATCHED
        changed.save()
        decide(rec, self.planner, "accept", "Go.")
        rec.refresh_from_db()
        outcomes = {c["appointment_id"]: c["outcome"] for c in rec.applied_changes}
        self.assertTrue(outcomes[changed.pk].startswith("skipped"))
        changed.refresh_from_db()
        self.assertEqual(changed.window_start, self.peak)

    def test_shadow_mode_logs_without_applying(self):
        rec = self.recs()[Recommendation.Action.HOLD_NOT_READY]
        with self.settings(PODSS={**PODSS, "SHADOW_MODE": True}):
            decide(rec, self.planner, "accept", "Shadow pilot.")
        rec.refresh_from_db()
        self.assertTrue(rec.shadow_mode)
        self.assertEqual(TruckAppointment.objects.filter(window_start=self.peak).count(), 100)

    def test_rerun_supersedes_pending(self):
        old = set(Recommendation.objects.filter(status="pending").values_list("pk", flat=True))
        forecasting.run_forecast(self.t, now=self.now)
        self.assertEqual(set(Recommendation.objects.filter(pk__in=old).values_list("status", flat=True)), {"superseded"})
