"""
Load clearly labelled SYNTHETIC demo data for the prototype (report section 7
feasibility note: "If real port data is unavailable, use clearly labelled
synthetic data for the demo").

Creates role groups and demo users, one pilot terminal, a history of truck
movements for KPI baselines and forecast evaluation, and a near-term plan
that reproduces the report's illustrative scenario: one upcoming window where
forecast truck arrivals exceed gate capacity and some cargo is not yet ready.
"""

import random
from datetime import datetime, timedelta

from django.contrib.auth.models import Group, User
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from operations import roles
from operations.models import (
    AuditLog, Cargo, DataSource, Recommendation, RiskForecast, Terminal, TerminalStatus, TruckAppointment, Vessel,
)
from operations.services import forecasting

# Trucks per hour of day for a typical weekday at full gate capacity.
HOURLY_PROFILE = [6, 5, 5, 5, 6, 8, 15, 22, 40, 42, 40, 38, 30, 30, 38, 38, 36, 34, 20, 20, 16, 12, 10, 8]
HAULIERS = ["Coastline Haulage", "Delta Freight Movers", "Harbour Link Logistics", "Greenway Trucking",
            "Atlantic Road Carriers", "Swift Gate Transport"]
CONSIGNEES = ["Lagoon Foods Ltd", "Northern Agro Imports", "Bright Pharma Distribution", "Metro Building Supplies",
              "Sahel Textiles", "Prime Electronics", "Riverbank Beverages", "Unity Auto Parts"]
AGENTS = ["Blue Anchor Shipping Agency", "Westbound Maritime Agents", "Gulf Coast Liner Services"]
VESSEL_NAMES = ["MV Ocean Pioneer", "MV Lagos Star", "MV Atlantic Grace", "MV Bight Explorer", "MV Delta Queen",
                "MV Niger Spirit", "MV Coral Bay", "MV Harmattan", "MV Gulf Trader", "MV Eko Voyager",
                "MV Benin Light", "MV Cape Runner"]
DEMO_USERS = [
    ("planner", roles.PLANNER), ("dispatcher", roles.DISPATCHER), ("agent", roles.SHIPPING_AGENT),
    ("liaison", roles.AGENCY_LIAISON), ("dataadmin", roles.DATA_ADMIN), ("viewer", roles.VIEWER),
]


class Command(BaseCommand):
    help = "Load labelled synthetic demo data (pilot terminal, history, near-term scenario, demo users)."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=21, help="Days of history to generate.")
        parser.add_argument("--seed", type=int, default=42)
        parser.add_argument("--password", default="podss-demo-2026", help="Password for all demo users.")
        parser.add_argument("--keep", action="store_true", help="Do not wipe existing operational data first.")
        parser.add_argument(
            "--now", default=None,
            help="Override the reference datetime (ISO 8601, e.g. 2026-12-08T08:00:00). "
                 "Defaults to the actual current time. Useful to seed data anchored to a future date.",
        )
        parser.add_argument(
            "--near-term-only", action="store_true",
            help=(
                "Refresh only the near-term scenario (current vessels, upcoming appointments, "
                "terminal status, forecasts, recommendations) without touching the historical "
                "baseline or demo users. Safe to run mid-demo to reset future-dated data."
            ),
        )

    def handle(self, *args, **opts):
        self.rng = random.Random(opts["seed"])
        if opts["now"]:
            naive = datetime.fromisoformat(opts["now"])
            self.now = timezone.make_aware(naive).replace(second=0, microsecond=0)
        else:
            self.now = timezone.now().replace(second=0, microsecond=0)

        if opts["near_term_only"]:
            self._handle_near_term_only()
            return

        with transaction.atomic():
            if not opts["keep"]:
                self._wipe()
            self._users(opts["password"])
            self._sources()
            self.terminal, _ = Terminal.objects.update_or_create(
                code="PILOT-T1",
                defaults=dict(name="Pilot Container Terminal (synthetic)", gate_lanes=4, trucks_per_lane_hour=12,
                              yard_capacity_teu=12000, handling_equipment_total=24),
            )
            self.counter = 0
            self._history(opts["days"])
            self._current_vessels()
            self._near_term()
            self._quality_examples()
            self._past_forecasts()
            fcs = forecasting.run_forecast(self.terminal, now=self.now)

        recs = Recommendation.objects.filter(status=Recommendation.Status.PENDING).count()
        self.stdout.write(self.style.SUCCESS(
            f"Synthetic demo data loaded: {TruckAppointment.objects.count()} appointments, "
            f"{Cargo.objects.count()} cargo records, {Vessel.objects.count()} vessels, "
            f"{RiskForecast.objects.count()} forecasts, {recs} pending recommendations "
            f"({sum(f.risk_level in ('high', 'critical') for f in fcs)} high/critical windows ahead)."
        ))
        self.stdout.write("Demo users (password: %s):" % opts["password"])
        for username, role in DEMO_USERS:
            self.stdout.write(f"  {username:<11} {role}")

    def _handle_near_term_only(self):
        """Refresh only the near-term scenario, leaving historical data and users intact."""
        self.terminal = Terminal.objects.filter(code="PILOT-T1").first()
        if not self.terminal:
            self.stderr.write(self.style.ERROR(
                "No PILOT-T1 terminal found. Run seed_demo without --near-term-only first."
            ))
            return

        cutoff = self.now - timedelta(days=1)

        with transaction.atomic():
            # Remove all recommendations and forecasts (regenerated in full below).
            Recommendation.objects.all().delete()
            RiskForecast.objects.all().delete()

            # Remove current/future vessels (not departed) and their cargo.
            live_vessel_ids = list(
                Vessel.objects.exclude(status=Vessel.Status.DEPARTED).values_list("pk", flat=True)
            )
            Cargo.objects.filter(vessel_id__in=live_vessel_ids).delete()
            Vessel.objects.filter(pk__in=live_vessel_ids).delete()

            # Remove appointments and linked cargo from the last day onward.
            future_appt_ids = list(
                TruckAppointment.objects.filter(window_start__gte=cutoff).values_list("pk", flat=True)
            )
            future_cargo_ids = list(
                TruckAppointment.objects.filter(pk__in=future_appt_ids)
                .exclude(cargo=None).values_list("cargo_id", flat=True)
            )
            TruckAppointment.objects.filter(pk__in=future_appt_ids).delete()
            Cargo.objects.filter(pk__in=future_cargo_ids).delete()

            # Remove ON_VESSEL cargo left over without an appointment.
            Cargo.objects.filter(readiness=Cargo.Readiness.ON_VESSEL).delete()

            # Remove the synthetic "current" terminal status record.
            TerminalStatus.objects.filter(observed_at__gte=cutoff).delete()

            # Seed the counter above the highest numeric suffix used in any existing
            # container ID (XXXXX0000000) or appointment reference (APT000000).
            import re as _re
            def _max_suffix(qs, field):
                val = qs.order_by(f"-{field}").values_list(field, flat=True).first()
                if val:
                    m = _re.search(r"\d+$", val)
                    if m:
                        return int(m.group())
                return 0
            self.counter = max(
                _max_suffix(Cargo.objects, "container_id"),
                _max_suffix(TruckAppointment.objects, "reference"),
            ) + 500

            self._sources()
            self._current_vessels()
            self._near_term()
            self._quality_examples()
            fcs = forecasting.run_forecast(self.terminal, now=self.now)

        recs = Recommendation.objects.filter(status=Recommendation.Status.PENDING).count()
        self.stdout.write(self.style.SUCCESS(
            f"Near-term scenario refreshed: {recs} pending recommendation(s), "
            f"{sum(f.risk_level in ('high', 'critical') for f in fcs)} high/critical window(s) ahead. "
            f"Historical baseline preserved."
        ))
        self.stdout.write("  admin       superuser (Django admin; existing password kept if it already existed)")

    # --- setup -------------------------------------------------------------
    def _wipe(self):
        for model in (Recommendation, RiskForecast, TruckAppointment, Cargo, Vessel, TerminalStatus, AuditLog):
            model.objects.all().delete()
        Terminal.objects.all().delete()
        DataSource.objects.filter(is_synthetic=True).delete()

    def _users(self, password):
        for role in roles.ALL_ROLES:
            Group.objects.get_or_create(name=role)
        for username, role in DEMO_USERS:
            user, _ = User.objects.get_or_create(username=username)
            user.set_password(password)
            user.save()
            user.groups.set([Group.objects.get(name=role)])
        # Never overwrite an existing admin (e.g. one created at deploy time).
        if not User.objects.filter(username="admin").exists():
            User.objects.create_superuser("admin", email="", password=password)

    def _sources(self):
        common = dict(owner="PODSS project team (synthetic demo)", is_synthetic=True, access_authorized=True,
                      lawful_purpose="Prototype demonstration only - no real port data", retention_days=90)
        mk = lambda name, minutes, desc: DataSource.objects.update_or_create(
            name=name, defaults=dict(expected_refresh_minutes=minutes, description=desc, **common))[0]
        self.src_status = mk("Synthetic terminal status feed", 60, "Gate queue, lanes, yard and equipment.")
        self.src_vessel = mk("Synthetic vessel schedule", 360, "Vessel ETA/ATA and status.")
        self.src_cargo = mk("Synthetic cargo status", 180, "Container readiness and clearance status.")
        self.src_truck = mk("Synthetic truck appointments", 60, "Appointments and gate events.")

    # --- helpers -----------------------------------------------------------
    def _ref(self, prefix):
        self.counter += 1
        return f"{prefix}{self.counter:06d}"

    def _container(self):
        self.counter += 1
        return f"{self.rng.choice(['MSKU', 'CMAU', 'MSCU', 'HLXU', 'ONEU'])}{self.counter:07d}"

    def _plate(self):
        r = self.rng
        return f"{r.choice(['LAG', 'APP', 'KJA', 'EKY', 'IKD'])}-{r.randint(100, 999)}{r.choice('ABCDEFGHJK')}{r.choice('ABCDEFGHJK')}"

    def _priority(self):
        x = self.rng.random()
        return Cargo.Priority.CRITICAL if x < 0.03 else Cargo.Priority.HIGH if x < 0.15 else Cargo.Priority.NORMAL

    def _local_hour(self, dt):
        return timezone.localtime(dt).hour

    # --- history -----------------------------------------------------------
    def _history(self, days):
        r = self.rng
        start = timezone.localtime(self.now - timedelta(days=days)).replace(minute=0)
        vessels = []
        t = start - timedelta(days=3)
        while t < self.now - timedelta(days=2):
            planned = t + timedelta(hours=r.randint(0, 12))
            eta = planned + timedelta(hours=r.randint(-6, 18))
            vessels.append(Vessel(
                terminal=self.terminal, source=self.src_vessel, last_updated=eta + timedelta(days=2),
                vessel_ref=f"IMO9{r.randint(100000, 999999)}", name=f"{r.choice(VESSEL_NAMES)} {len(vessels) + 1}",
                shipping_agent=r.choice(AGENTS), planned_arrival=planned, eta=eta, ata=eta,
                status=Vessel.Status.DEPARTED,
            ))
            t += timedelta(hours=r.randint(18, 30))
        Vessel.objects.bulk_create(vessels)
        vessels = list(Vessel.objects.filter(terminal=self.terminal).order_by("ata"))

        statuses, cargo, appts = [], [], []
        day_factor = {}
        hour = start
        while hour < self.now:
            local = timezone.localtime(hour)
            day = local.date()
            if day not in day_factor:
                weekend = local.weekday() >= 5
                day_factor[day] = r.uniform(0.55, 0.75) if weekend else r.uniform(0.85, 1.25)
            n = max(0, int(r.gauss(HOURLY_PROFILE[local.hour] * day_factor[day], 2)))
            lanes = 4 if r.random() > 0.1 else 3
            equipment = r.randint(19, 24)
            hourly_cap = lanes * self.terminal.trucks_per_lane_hour * equipment / 24
            overload = max(0.0, n * 0.9 - hourly_cap)
            statuses.append(TerminalStatus(
                terminal=self.terminal, source=self.src_status, observed_at=hour, last_updated=hour,
                gate_queue_trucks=int(n * 0.25 + overload * 1.5 + r.randint(0, 4)), gate_lanes_open=lanes,
                yard_occupancy_teu=int(self.terminal.yard_capacity_teu * r.uniform(0.62, 0.86)),
                equipment_available=equipment,
            ))
            eligible = [v for v in vessels if v.ata and v.ata < hour - timedelta(hours=12)][-4:]
            for _ in range(n):
                slot = hour  # one-hour appointment slots
                c = Cargo(
                    terminal=self.terminal, source=self.src_cargo, container_id=self._container(),
                    vessel=r.choice(eligible) if eligible else None, consignee=r.choice(CONSIGNEES),
                    size_teu=r.choice([1, 2, 2]), priority=self._priority(),
                )
                a = TruckAppointment(
                    terminal=self.terminal, source=self.src_truck, reference=self._ref("APT"),
                    truck_plate=self._plate(), haulier=r.choice(HAULIERS),
                    window_start=slot, window_end=slot + timedelta(hours=1),
                )
                if r.random() < 0.09 or slot + timedelta(hours=1) > self.now:
                    # no-show (or slot too recent to have completed: leave out of history)
                    if slot + timedelta(hours=1) > self.now:
                        continue
                    a.status = TruckAppointment.Status.NO_SHOW
                    a.last_updated = slot + timedelta(hours=2)
                    c.readiness, c.clearance = Cargo.Readiness.READY, Cargo.Clearance.RELEASED
                    c.ready_at = slot - timedelta(hours=r.uniform(4, 48))
                    c.last_updated = self.now - timedelta(minutes=r.randint(5, 120))
                else:
                    arrived = slot + timedelta(minutes=r.randint(-20, 55))
                    wait = timedelta(minutes=max(3, r.gauss(12 + overload * 2.5, 6)))
                    service = timedelta(minutes=max(20, r.gauss(48, 12)))
                    a.arrived_at, a.gate_in_at = arrived, arrived + wait
                    a.gate_out_at = a.gate_in_at + service
                    if a.gate_out_at > self.now:
                        continue
                    a.status = TruckAppointment.Status.COMPLETED
                    a.last_updated = a.gate_out_at
                    c.readiness, c.clearance = Cargo.Readiness.EXITED, Cargo.Clearance.RELEASED
                    c.ready_at = arrived - timedelta(hours=r.uniform(2, 72))
                    c.exited_at = a.gate_out_at
                    c.last_updated = a.gate_out_at
                cargo.append(c)
                appts.append(a)
            hour += timedelta(hours=1)

        TerminalStatus.objects.bulk_create(statuses, batch_size=1000)
        Cargo.objects.bulk_create(cargo, batch_size=1000)
        by_container = dict(Cargo.objects.filter(terminal=self.terminal).values_list("container_id", "pk"))
        for a, c in zip(appts, cargo):
            a.cargo_id = by_container[c.container_id]
        TruckAppointment.objects.bulk_create(appts, batch_size=1000)

    # --- present ------------------------------------------------------------
    def _current_vessels(self):
        r = self.rng
        now = self.now
        specs = [
            ("MV Atlantic Grace", Vessel.Status.WORKING, -30, -26),
            ("MV Lagos Star", Vessel.Status.AT_BERTH, -10, -8),
            ("MV Gulf Trader", Vessel.Status.APPROACHING, 6, 9),
            ("MV Bight Explorer", Vessel.Status.SCHEDULED, 30, 30),
            ("MV Coral Bay", Vessel.Status.SCHEDULED, 52, 61),
        ]
        self.current_vessels = []
        for name, status, planned_h, eta_h in specs:
            eta = now + timedelta(hours=eta_h)
            self.current_vessels.append(Vessel.objects.create(
                terminal=self.terminal, source=self.src_vessel, last_updated=now - timedelta(minutes=r.randint(10, 200)),
                vessel_ref=f"IMO9{r.randint(100000, 999999)}", name=name, shipping_agent=r.choice(AGENTS),
                planned_arrival=now + timedelta(hours=planned_h), eta=eta,
                ata=eta if eta_h < 0 else None, status=status,
            ))
        # Cargo still on arriving vessels.
        for v in self.current_vessels[2:]:
            Cargo.objects.bulk_create([
                Cargo(terminal=self.terminal, source=self.src_cargo, container_id=self._container(), vessel=v,
                      consignee=r.choice(CONSIGNEES), size_teu=r.choice([1, 2, 2]), priority=self._priority(),
                      readiness=Cargo.Readiness.ON_VESSEL, clearance=r.choice([Cargo.Clearance.PENDING] * 3 + [Cargo.Clearance.INSPECTION]),
                      last_updated=self.now - timedelta(minutes=r.randint(10, 150)))
                for _ in range(r.randint(40, 80))
            ])

    def _near_term(self):
        """Appointments from now through the forecast horizon, with one engineered peak."""
        r = self.rng
        wh = forecasting.cfg("WINDOW_HOURS")
        starts = forecasting.window_starts(self.now, wh, forecasting.cfg("HORIZON_HOURS") + wh)
        peak_idx = next(i for i, s in enumerate(starts) if s >= self.now + timedelta(hours=2))
        working = self.current_vessels[:2]

        # Current terminal status: one lane closed, a few machines down.
        TerminalStatus.objects.create(
            terminal=self.terminal, source=self.src_status, observed_at=self.now - timedelta(minutes=12),
            last_updated=self.now - timedelta(minutes=12), gate_queue_trucks=14, gate_lanes_open=3,
            yard_occupancy_teu=int(self.terminal.yard_capacity_teu * 0.83), equipment_available=22,
            notes="Lane 4 closed for maintenance (synthetic).",
        )
        cap_window = 3 * self.terminal.trucks_per_lane_hour * wh * 22 / 24

        for i, ws in enumerate(starts):
            if i == peak_idx:
                total, not_ready_share = int(cap_window * 1.3 / 0.9), 0.16
            elif i == peak_idx + 1:
                total, not_ready_share = int(cap_window * 0.45 / 0.9), 0.08
            else:
                hours = [timezone.localtime(ws + timedelta(hours=h)).hour for h in range(wh)]
                total, not_ready_share = int(sum(HOURLY_PROFILE[h] for h in hours) * 0.7), 0.08
            for k in range(total):
                slot = ws + timedelta(hours=k * wh // max(total, 1))
                not_ready = r.random() < not_ready_share
                readiness = Cargo.Readiness.IN_YARD if not_ready and r.random() < 0.5 else Cargo.Readiness.READY
                clearance = (r.choice([Cargo.Clearance.INSPECTION, Cargo.Clearance.HOLD, Cargo.Clearance.PENDING])
                             if not_ready and readiness == Cargo.Readiness.READY else
                             r.choice([Cargo.Clearance.RELEASED, Cargo.Clearance.INSPECTION]) if not_ready
                             else Cargo.Clearance.RELEASED)
                c = Cargo.objects.create(
                    terminal=self.terminal, source=self.src_cargo, container_id=self._container(),
                    vessel=r.choice(working), consignee=r.choice(CONSIGNEES), size_teu=r.choice([1, 2, 2]),
                    priority=self._priority(), readiness=readiness, clearance=clearance,
                    ready_at=self.now - timedelta(hours=r.uniform(1, 30)) if readiness == Cargo.Readiness.READY and clearance == Cargo.Clearance.RELEASED else None,
                    last_updated=self.now - timedelta(minutes=r.randint(5, 150)),
                )
                a = TruckAppointment(
                    terminal=self.terminal, source=self.src_truck, reference=self._ref("APT"), cargo=c,
                    truck_plate=self._plate(), haulier=r.choice(HAULIERS),
                    window_start=slot, window_end=slot + timedelta(hours=1),
                    last_updated=self.now - timedelta(minutes=r.randint(2, 50)),
                )
                arrival = slot + timedelta(minutes=r.randint(-10, 50))
                if arrival <= self.now:
                    # Earlier in the current window: truck has already arrived.
                    a.arrived_at = arrival
                    a.gate_in_at = a.arrived_at + timedelta(minutes=r.randint(8, 30))
                    a.gate_out_at = a.gate_in_at + timedelta(minutes=r.randint(30, 60))
                    if a.gate_in_at > self.now:
                        a.status, a.gate_in_at, a.gate_out_at = TruckAppointment.Status.ARRIVED, None, None
                    elif a.gate_out_at <= self.now:
                        a.status = TruckAppointment.Status.COMPLETED
                        c.readiness, c.clearance, c.exited_at = Cargo.Readiness.EXITED, Cargo.Clearance.RELEASED, a.gate_out_at
                        c.ready_at = c.ready_at or a.arrived_at - timedelta(hours=6)
                        c.save()
                    else:
                        a.status, a.gate_out_at = TruckAppointment.Status.GATE_IN, None
                elif slot <= self.now + timedelta(hours=1) and r.random() < 0.6:
                    a.status = TruckAppointment.Status.DISPATCHED
                a.save()

    def _quality_examples(self):
        """A handful of realistic data problems so the quality checks have something to flag."""
        now = self.now
        open_cargo = list(Cargo.objects.filter(readiness=Cargo.Readiness.ON_VESSEL)[:3])
        if open_cargo:
            open_cargo[0].consignee = ""
            open_cargo[0].save()
            open_cargo[1].last_updated = now - timedelta(hours=11)
            open_cargo[1].save()
        late = self.current_vessels[2]
        late.eta = now - timedelta(hours=3)
        late.save()
        appt = TruckAppointment.objects.filter(status=TruckAppointment.Status.BOOKED).order_by("-window_start").first()
        if appt:
            appt.haulier = ""
            appt.save()

    def _past_forecasts(self):
        """Forecasts as they would have been made one hour before each recent window, for evaluation."""
        wh = forecasting.cfg("WINDOW_HOURS")
        starts = forecasting.window_starts(self.now - timedelta(days=7), wh, 7 * 24)
        for ws in starts:
            as_of = ws - timedelta(hours=1)
            if ws + timedelta(hours=wh) > self.now:
                break
            # Only the window about to start is kept from each run, to keep the table small.
            created = forecasting.run_forecast(self.terminal, now=as_of, with_recommendations=False)
            RiskForecast.objects.filter(pk__in=[f.pk for f in created]).exclude(window_start=ws).delete()
        AuditLog.objects.filter(action="forecast.run").delete()
