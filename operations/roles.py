"""Role-based access, mapped to the stakeholders in report section 13."""

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

PLANNER = "Operations Planner"
DISPATCHER = "Truck Dispatcher"
SHIPPING_AGENT = "Shipping Agent"
AGENCY_LIAISON = "Agency Liaison"
DATA_ADMIN = "Data Administrator"
VIEWER = "Viewer"

ALL_ROLES = [PLANNER, DISPATCHER, SHIPPING_AGENT, AGENCY_LIAISON, DATA_ADMIN, VIEWER]

ROLE_DESCRIPTIONS = {
    PLANNER: "Port/terminal operations: runs forecasts and approves, edits or rejects recommendations.",
    DISPATCHER: "Truck operator/dispatcher: views risk and uploads appointment and gate events.",
    SHIPPING_AGENT: "Shipping line/agent: uploads vessel ETA and manifest/container details.",
    AGENCY_LIAISON: "Customs and agency liaison: records clearance status (decisions stay with the agency).",
    DATA_ADMIN: "Data owner/administrator: manages sources, uploads any data, reviews the audit log.",
    VIEWER: "Cargo owner/consignee or observer: read-only operational view.",
}

# What each capability requires.
CAN_DECIDE = {PLANNER}
CAN_RUN_FORECAST = {PLANNER, DATA_ADMIN}
CAN_VIEW_AUDIT = {PLANNER, DATA_ADMIN}
CAN_APPROVE_ACCESS = {DATA_ADMIN}
# Roles a Data Administrator may grant. Granting Data Administrator itself is
# reserved for superusers, so no one can escalate their own approval power.
GRANTABLE_BY_DATA_ADMIN = [r for r in ALL_ROLES if r != DATA_ADMIN]
INGEST_PERMISSIONS = {
    "terminal_status": {PLANNER, DATA_ADMIN},
    "vessels": {SHIPPING_AGENT, DATA_ADMIN},
    "cargo": {SHIPPING_AGENT, AGENCY_LIAISON, DATA_ADMIN},
    "appointments": {DISPATCHER, DATA_ADMIN},
}


def user_roles(user):
    if not user.is_authenticated:
        return set()
    if user.is_superuser:
        return set(ALL_ROLES)
    return set(user.groups.values_list("name", flat=True))


def has_role(user, roles):
    return bool(user_roles(user) & set(roles))


def role_required(roles):
    def decorator(view):
        @login_required
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not has_role(request.user, roles):
                raise PermissionDenied("Your role does not allow this action.")
            return view(request, *args, **kwargs)

        return wrapped

    return decorator


def grantable_roles(user):
    if user.is_superuser:
        return list(ALL_ROLES)
    if has_role(user, CAN_APPROVE_ACCESS):
        return list(GRANTABLE_BY_DATA_ADMIN)
    return []
