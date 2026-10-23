from django.contrib import admin

from .models import AccessRequest, AuditLog, Cargo, DataSource, Recommendation, RiskForecast, Terminal, TerminalStatus, TruckAppointment, Vessel


@admin.register(DataSource)
class DataSourceAdmin(admin.ModelAdmin):
    list_display = ("name", "owner", "expected_refresh_minutes", "access_authorized", "is_synthetic", "retention_days")
    list_filter = ("access_authorized", "is_synthetic")


@admin.register(Terminal)
class TerminalAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "gate_lanes", "trucks_per_lane_hour", "yard_capacity_teu", "handling_equipment_total")


@admin.register(TerminalStatus)
class TerminalStatusAdmin(admin.ModelAdmin):
    list_display = ("terminal", "observed_at", "gate_queue_trucks", "gate_lanes_open", "yard_occupancy_teu", "equipment_available")
    list_filter = ("terminal",)
    date_hierarchy = "observed_at"


@admin.register(Vessel)
class VesselAdmin(admin.ModelAdmin):
    list_display = ("vessel_ref", "name", "shipping_agent", "planned_arrival", "eta", "ata", "status", "last_updated")
    list_filter = ("status", "terminal")
    search_fields = ("vessel_ref", "name", "shipping_agent")


@admin.register(Cargo)
class CargoAdmin(admin.ModelAdmin):
    list_display = ("container_id", "vessel", "consignee", "priority", "readiness", "clearance", "ready_at", "exited_at")
    list_filter = ("readiness", "clearance", "priority", "terminal")
    search_fields = ("container_id", "consignee")


@admin.register(TruckAppointment)
class TruckAppointmentAdmin(admin.ModelAdmin):
    list_display = ("reference", "truck_plate", "haulier", "cargo", "window_start", "status", "arrived_at", "gate_out_at")
    list_filter = ("status", "terminal")
    search_fields = ("reference", "truck_plate", "haulier", "cargo__container_id")
    date_hierarchy = "window_start"
    raw_id_fields = ("cargo",)


@admin.register(RiskForecast)
class RiskForecastAdmin(admin.ModelAdmin):
    list_display = ("terminal", "window_start", "generated_at", "expected_arrivals", "capacity", "utilisation", "risk_level", "confidence")
    list_filter = ("risk_level", "confidence", "method")
    date_hierarchy = "window_start"


@admin.register(Recommendation)
class RecommendationAdmin(admin.ModelAdmin):
    list_display = ("id", "title", "action", "status", "rank", "decided_by", "decided_at")
    list_filter = ("status", "action")
    readonly_fields = ("decided_by", "decided_at", "decision_reason", "applied_changes", "shadow_mode")


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    """Read-only: the audit trail must not be edited."""

    list_display = ("timestamp", "user", "action", "object_type", "object_id")
    list_filter = ("action",)
    search_fields = ("action", "object_id")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AccessRequest)
class AccessRequestAdmin(admin.ModelAdmin):
    list_display = ("user", "organisation", "requested_role", "status", "granted_role", "reviewed_by", "created_at")
    list_filter = ("status", "requested_role")
    search_fields = ("user__username", "user__email", "organisation")
    readonly_fields = ("reviewed_by", "reviewed_at")
