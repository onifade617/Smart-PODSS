"""
Operational data model for the Smart Port Operations DSS.

Entities follow the TBPM actor chain: shipping line/agent (vessels), cargo
owner / customs (cargo readiness and clearance), terminal operator (terminal
status), truck operator (appointments). Every operational record carries its
data source and a `last_updated` timestamp so freshness can be checked.

No monetary fields exist anywhere in this model by design.
"""

from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone


class DataSource(models.Model):
    """An authorized source of operational records (report section 9)."""

    name = models.CharField(max_length=120, unique=True)
    owner = models.CharField(max_length=120, help_text="Data owner who authorized access.")
    description = models.TextField(blank=True)
    lawful_purpose = models.CharField(max_length=255, blank=True)
    expected_refresh_minutes = models.PositiveIntegerField(
        default=60, help_text="How often records from this source are expected to update."
    )
    access_authorized = models.BooleanField(
        default=False, help_text="Data owner has granted permission to use this source."
    )
    is_synthetic = models.BooleanField(
        default=False, help_text="Generated demo data. Always labelled as synthetic in the UI."
    )
    retention_days = models.PositiveIntegerField(default=365)

    def __str__(self):
        return f"{self.name}{' (synthetic)' if self.is_synthetic else ''}"


class SourcedRecord(models.Model):
    """Common provenance + freshness fields for operational records."""

    source = models.ForeignKey(DataSource, on_delete=models.PROTECT, related_name="+")
    last_updated = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        abstract = True

    def is_stale(self, now=None):
        now = now or timezone.now()
        factor = settings.PODSS["STALE_FACTOR"]
        limit = timedelta(minutes=self.source.expected_refresh_minutes * factor)
        return now - self.last_updated > limit


class Terminal(models.Model):
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=120)
    gate_lanes = models.PositiveIntegerField(default=4)
    trucks_per_lane_hour = models.PositiveIntegerField(
        default=12, help_text="Estimated gate/handling throughput per lane per hour."
    )
    yard_capacity_teu = models.PositiveIntegerField(default=10000)
    handling_equipment_total = models.PositiveIntegerField(default=20)

    def __str__(self):
        return f"{self.code} - {self.name}"

    @property
    def gate_capacity_per_hour(self):
        return self.gate_lanes * self.trucks_per_lane_hour

    def latest_status(self):
        return self.statuses.order_by("-observed_at").first()


class TerminalStatus(SourcedRecord):
    """Point-in-time observation of gate queue, yard and equipment."""

    terminal = models.ForeignKey(Terminal, on_delete=models.CASCADE, related_name="statuses")
    observed_at = models.DateTimeField(default=timezone.now, db_index=True)
    gate_queue_trucks = models.PositiveIntegerField()
    gate_lanes_open = models.PositiveIntegerField()
    yard_occupancy_teu = models.PositiveIntegerField()
    equipment_available = models.PositiveIntegerField()
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name_plural = "terminal statuses"
        ordering = ["-observed_at"]

    def __str__(self):
        return f"{self.terminal.code} @ {self.observed_at:%Y-%m-%d %H:%M}"

    @property
    def yard_occupancy_pct(self):
        cap = self.terminal.yard_capacity_teu
        return round(100 * self.yard_occupancy_teu / cap, 1) if cap else None

    @property
    def equipment_pct(self):
        total = self.terminal.handling_equipment_total
        return round(100 * self.equipment_available / total, 1) if total else None


class Vessel(SourcedRecord):
    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        APPROACHING = "approaching", "Approaching"
        AT_BERTH = "at_berth", "At berth"
        WORKING = "working", "Working cargo"
        DEPARTED = "departed", "Departed"

    terminal = models.ForeignKey(Terminal, on_delete=models.CASCADE, related_name="vessels")
    vessel_ref = models.CharField("Vessel ID", max_length=40, unique=True, help_text="IMO number or call reference.")
    name = models.CharField(max_length=120)
    shipping_agent = models.CharField(max_length=120, blank=True)
    planned_arrival = models.DateTimeField()
    eta = models.DateTimeField("ETA", null=True, blank=True)
    ata = models.DateTimeField("ATA", null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SCHEDULED)

    class Meta:
        ordering = ["eta", "planned_arrival"]

    def __str__(self):
        return f"{self.name} ({self.vessel_ref})"

    @property
    def eta_delay(self):
        if self.eta and self.planned_arrival:
            return self.eta - self.planned_arrival
        return None


class Cargo(SourcedRecord):
    class Readiness(models.TextChoices):
        ON_VESSEL = "on_vessel", "On vessel"
        IN_YARD = "in_yard", "In yard - not ready"
        READY = "ready", "Ready for pickup"
        EXITED = "exited", "Exited terminal"

    class Clearance(models.TextChoices):
        PENDING = "pending", "Declaration pending"
        INSPECTION = "inspection", "Under inspection"
        HOLD = "hold", "On hold"
        RELEASED = "released", "Released"

    class Priority(models.TextChoices):
        NORMAL = "normal", "Normal"
        HIGH = "high", "High"
        CRITICAL = "critical", "Critical / perishable"

    terminal = models.ForeignKey(Terminal, on_delete=models.CASCADE, related_name="cargo")
    container_id = models.CharField(max_length=20, unique=True)
    vessel = models.ForeignKey(Vessel, on_delete=models.SET_NULL, null=True, blank=True, related_name="cargo")
    consignee = models.CharField(max_length=120, blank=True)
    size_teu = models.PositiveSmallIntegerField(default=2, choices=[(1, "20ft (1 TEU)"), (2, "40ft (2 TEU)")])
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.NORMAL)
    readiness = models.CharField(max_length=12, choices=Readiness.choices, default=Readiness.ON_VESSEL)
    clearance = models.CharField(
        max_length=12,
        choices=Clearance.choices,
        default=Clearance.PENDING,
        help_text="Recorded from the agency interface. PODSS never makes release decisions.",
    )
    ready_at = models.DateTimeField(null=True, blank=True, help_text="Agreed readiness milestone.")
    exited_at = models.DateTimeField(null=True, blank=True, help_text="Terminal-exit milestone.")

    class Meta:
        verbose_name_plural = "cargo"
        ordering = ["container_id"]

    def __str__(self):
        return self.container_id

    @property
    def is_collectable(self):
        return self.readiness == self.Readiness.READY and self.clearance == self.Clearance.RELEASED


class TruckAppointment(SourcedRecord):
    class Status(models.TextChoices):
        BOOKED = "booked", "Booked"
        DISPATCHED = "dispatched", "Dispatched"
        ARRIVED = "arrived", "Arrived / queuing"
        GATE_IN = "gate_in", "Inside terminal"
        COMPLETED = "completed", "Completed (gate-out)"
        NO_SHOW = "no_show", "No-show"
        CANCELLED = "cancelled", "Cancelled"

    ACTIVE_STATUSES = (Status.BOOKED, Status.DISPATCHED)

    terminal = models.ForeignKey(Terminal, on_delete=models.CASCADE, related_name="appointments")
    reference = models.CharField(max_length=40, unique=True)
    cargo = models.ForeignKey(Cargo, on_delete=models.SET_NULL, null=True, blank=True, related_name="appointments")
    truck_plate = models.CharField(max_length=20)
    haulier = models.CharField("Truck operator", max_length=120, blank=True)
    window_start = models.DateTimeField(db_index=True)
    window_end = models.DateTimeField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.BOOKED)
    arrived_at = models.DateTimeField(null=True, blank=True)
    gate_in_at = models.DateTimeField(null=True, blank=True)
    gate_out_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["window_start"]

    def __str__(self):
        return f"{self.reference} ({self.truck_plate})"

    @property
    def turnaround(self):
        if self.arrived_at and self.gate_out_at:
            return self.gate_out_at - self.arrived_at
        return None

    @property
    def queue_wait(self):
        if self.arrived_at and self.gate_in_at:
            return self.gate_in_at - self.arrived_at
        return None


class RiskForecast(models.Model):
    """Congestion risk for one future time window at one terminal."""

    class Level(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"
        CRITICAL = "critical", "Critical"

    class Confidence(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"

    terminal = models.ForeignKey(Terminal, on_delete=models.CASCADE, related_name="forecasts")
    generated_at = models.DateTimeField(default=timezone.now, db_index=True)
    window_start = models.DateTimeField(db_index=True)
    window_end = models.DateTimeField()
    method = models.CharField(max_length=40, default="rule_based_v1")
    scheduled_appointments = models.PositiveIntegerField()
    expected_arrivals = models.FloatField()
    expected_low = models.FloatField()
    expected_high = models.FloatField()
    capacity = models.FloatField()
    utilisation = models.FloatField()
    not_ready_count = models.PositiveIntegerField(default=0)
    risk_level = models.CharField(max_length=10, choices=Level.choices)
    confidence = models.CharField(max_length=10, choices=Confidence.choices)
    rationale = models.TextField()
    inputs = models.JSONField(default=dict, help_text="Inputs and assumptions used, for audit.")

    class Meta:
        ordering = ["window_start", "-generated_at"]

    def __str__(self):
        return f"{self.terminal.code} {self.window_start:%d %b %H:%M} {self.risk_level}"

    @property
    def utilisation_pct(self):
        return round(self.utilisation * 100)


class Recommendation(models.Model):
    class Action(models.TextChoices):
        HOLD_NOT_READY = "hold_not_ready", "Re-time trucks for cargo that is not yet collectable"
        SHIFT_APPOINTMENTS = "shift_appointments", "Shift eligible appointments to less-loaded windows"
        ESCALATE_CAPACITY = "escalate_capacity", "Escalate gate/handling capacity constraint"

    class Status(models.TextChoices):
        PENDING = "pending", "Awaiting decision"
        ACCEPTED = "accepted", "Accepted"
        EDITED = "edited", "Accepted with edits"
        REJECTED = "rejected", "Rejected"
        SUPERSEDED = "superseded", "Superseded by newer forecast"

    forecast = models.ForeignKey(RiskForecast, on_delete=models.CASCADE, related_name="recommendations")
    terminal = models.ForeignKey(Terminal, on_delete=models.CASCADE, related_name="recommendations")
    created_at = models.DateTimeField(default=timezone.now)
    rank = models.PositiveSmallIntegerField()
    score = models.FloatField(help_text="Higher = more expected relief; used for ranking.")
    action = models.CharField(max_length=30, choices=Action.choices)
    title = models.CharField(max_length=200)
    rationale = models.TextField()
    assumptions = models.TextField(blank=True)
    tradeoffs = models.TextField(blank=True)
    confidence = models.CharField(max_length=10, choices=RiskForecast.Confidence.choices)
    proposed_changes = models.JSONField(
        default=list,
        help_text="List of appointment changes: {appointment_id, reference, from_start, to_start, to_end, reason}.",
    )
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_reason = models.TextField(blank=True)
    applied_changes = models.JSONField(default=list, blank=True)
    shadow_mode = models.BooleanField(default=False, help_text="Decision logged but not applied to operations.")

    class Meta:
        ordering = ["forecast__window_start", "rank"]

    def __str__(self):
        return f"#{self.pk} {self.title}"

    @property
    def is_open(self):
        return self.status == self.Status.PENDING


class AuditLog(models.Model):
    """Append-only trail of decisions, ingestions and forecast runs."""

    timestamp = models.DateTimeField(default=timezone.now, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    action = models.CharField(max_length=60)
    object_type = models.CharField(max_length=60, blank=True)
    object_id = models.CharField(max_length=60, blank=True)
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-timestamp"]

    def __str__(self):
        return f"{self.timestamp:%Y-%m-%d %H:%M} {self.action}"


class AccessRequest(models.Model):
    """
    A self-service request for an account. The user stays inactive, with no
    role, until a Data Administrator approves it (report section 12: role-based
    access for sensitive operational data).
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Awaiting approval"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="access_request")
    organisation = models.CharField(max_length=150)
    job_title = models.CharField(max_length=120, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    requested_role = models.CharField(max_length=40)
    justification = models.TextField(help_text="Why this person needs access and what they will use it for.")
    created_at = models.DateTimeField(default=timezone.now)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    granted_role = models.CharField(max_length=40, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user.username} -> {self.requested_role} ({self.status})"
