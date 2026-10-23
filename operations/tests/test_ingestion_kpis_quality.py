import io
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from operations.models import AuditLog, Cargo, TruckAppointment
from operations.services import ingestion, kpis, quality

from . import factories as f


class IngestionTests(TestCase):
    def setUp(self):
        self.src = f.source()
        self.t = f.terminal(code="PT1")

    def run_csv(self, dataset, text):
        return ingestion.import_csv(dataset, io.BytesIO(text.encode()), self.src)

    def test_create_then_partial_update(self):
        r = self.run_csv("cargo", "terminal_code,container_id,consignee,readiness,clearance\n"
                                  "PT1,MSKU0000001,Acme,in_yard,inspection\n")
        self.assertTrue(r.ok, r.errors)
        self.assertEqual(r.created, 1)
        r = self.run_csv("cargo", "terminal_code,container_id,clearance\nPT1,MSKU0000001,released\n")
        self.assertEqual(r.updated, 1)
        c = Cargo.objects.get(container_id="MSKU0000001")
        self.assertEqual((c.consignee, c.readiness, c.clearance), ("Acme", "in_yard", "released"))
        self.assertTrue(AuditLog.objects.filter(action="data.import").exists())

    def test_any_bad_row_imports_nothing(self):
        r = self.run_csv("appointments",
                         "terminal_code,reference,truck_plate,window_start,window_end,status\n"
                         "PT1,R1,ABC,2026-10-23 10:00,2026-10-23 11:00,booked\n"
                         "PT1,R2,ABC,not-a-date,2026-10-23 11:00,flying\n"
                         "XX,R3,ABC,2026-10-23 10:00,2026-10-23 11:00,booked\n")
        self.assertFalse(r.ok)
        self.assertEqual(len(r.errors), 2)
        self.assertIn("window_start", r.errors[0])
        self.assertIn("status", r.errors[0])
        self.assertIn("unknown terminal_code", r.errors[1])
        self.assertFalse(TruckAppointment.objects.exists())

    def test_unknown_column_rejected(self):
        r = self.run_csv("vessels", "terminal_code,vessel_ref,payment_amount\nPT1,IMO1,100\n")
        self.assertFalse(r.ok)
        self.assertIn("Unknown column", r.errors[0])

    def test_new_record_requires_fields(self):
        r = self.run_csv("vessels", "terminal_code,vessel_ref,name\nPT1,IMO1,MV Test\n")
        self.assertIn("planned_arrival", r.errors[0])

    def test_terminal_status_appends(self):
        text = ("terminal_code,observed_at,gate_queue_trucks,gate_lanes_open,yard_occupancy_teu,equipment_available\n"
                "PT1,2026-10-23T10:00:00+01:00,5,2,400,9\n")
        self.assertEqual(self.run_csv("terminal_status", text).created, 1)
        self.assertEqual(self.run_csv("terminal_status", text).created, 1)


class KpiTests(TestCase):
    def test_percentile(self):
        self.assertEqual(kpis.percentile([1, 2, 3, 4, 5], 50), 3)
        self.assertAlmostEqual(kpis.percentile(list(range(1, 11)), 90), 9.1)
        self.assertIsNone(kpis.percentile([], 50))

    def test_turnaround_and_wait(self):
        src, t = f.source(), f.terminal()
        now = timezone.now()
        for minutes in (30, 60, 90):
            arrived = now - timedelta(hours=5)
            f.appointment(t, src, arrived, status="completed", arrived_at=arrived,
                          gate_in_at=arrived + timedelta(minutes=10), gate_out_at=arrived + timedelta(minutes=minutes))
        turnaround, wait = kpis.truck_metrics(t, now - timedelta(days=1), now)
        self.assertEqual(turnaround, {"n": 3, "median": 60.0, "p90": 84.0})
        self.assertEqual(wait["median"], 10.0)


class QualityTests(TestCase):
    def test_flags_conflicts_missing_and_stale(self):
        src, t = f.source(expected_refresh_minutes=60), f.terminal()
        now = timezone.now()
        f.cargo(t, src, container_id="C1", consignee="")
        f.cargo(t, src, container_id="C2", last_updated=now - timedelta(hours=3))
        f.cargo(t, src, container_id="C3", readiness=Cargo.Readiness.EXITED)  # no exit time
        f.appointment(t, src, now + timedelta(hours=1), reference="A1",
                      arrived_at=now, gate_in_at=now - timedelta(minutes=5))
        report = quality.assess(t, now)
        kinds = {(i.ref, i.kind) for i in report["issues"]}
        self.assertIn(("C1", "missing"), kinds)
        self.assertIn(("C2", "stale"), kinds)
        self.assertIn(("C3", "conflict"), kinds)
        self.assertIn(("A1", "conflict"), kinds)
        self.assertTrue(report["status_stale"])  # no terminal status at all
