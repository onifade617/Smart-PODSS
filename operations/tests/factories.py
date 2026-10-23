from datetime import timedelta
from itertools import count

from django.contrib.auth.models import Group, User
from django.utils import timezone

from operations import roles
from operations.models import Cargo, DataSource, Terminal, TerminalStatus, TruckAppointment

_seq = count(1)


def source(**kw):
    defaults = dict(name=f"Test source {next(_seq)}", owner="Test", access_authorized=True, expected_refresh_minutes=60)
    defaults.update(kw)
    return DataSource.objects.create(**defaults)


def terminal(**kw):
    defaults = dict(code=f"T{next(_seq)}", name="Test terminal", gate_lanes=2, trucks_per_lane_hour=10,
                    yard_capacity_teu=1000, handling_equipment_total=10)
    defaults.update(kw)
    return Terminal.objects.create(**defaults)


def status(term, src, observed_at=None, **kw):
    observed_at = observed_at or timezone.now() - timedelta(minutes=5)
    defaults = dict(gate_queue_trucks=0, gate_lanes_open=term.gate_lanes, yard_occupancy_teu=500,
                    equipment_available=term.handling_equipment_total)
    defaults.update(kw)
    return TerminalStatus.objects.create(terminal=term, source=src, observed_at=observed_at,
                                         last_updated=observed_at, **defaults)


def cargo(term, src, collectable=True, **kw):
    defaults = dict(
        container_id=f"TEST{next(_seq):07d}", consignee="Consignee",
        readiness=Cargo.Readiness.READY if collectable else Cargo.Readiness.IN_YARD,
        clearance=Cargo.Clearance.RELEASED if collectable else Cargo.Clearance.INSPECTION,
    )
    defaults.update(kw)
    return Cargo.objects.create(terminal=term, source=src, **defaults)


def appointment(term, src, start, cargo_obj=None, **kw):
    defaults = dict(reference=f"A{next(_seq):06d}", truck_plate="ABC-123XY", haulier="Haulier",
                    window_start=start, window_end=start + timedelta(hours=1), cargo=cargo_obj)
    defaults.update(kw)
    return TruckAppointment.objects.create(terminal=term, source=src, **defaults)


def user(username, role=None, password="pw-for-tests-123"):
    u = User.objects.create_user(username=username, password=password)
    if role:
        group, _ = Group.objects.get_or_create(name=role)
        u.groups.add(group)
    return u


def planner():
    return user(f"planner{next(_seq)}", roles.PLANNER)
