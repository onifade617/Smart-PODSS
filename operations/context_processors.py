from django.conf import settings

from . import roles
from .models import AccessRequest, DataSource, Recommendation


def podss(request):
    if not request.user.is_authenticated:
        return {}
    public_demo = getattr(request, "public_demo", False)
    user_roles = roles.user_roles(request.user)
    can_approve = bool(user_roles & roles.CAN_APPROVE_ACCESS)
    return {
        "public_demo": public_demo,
        "can_approve_access": can_approve,
        "pending_access_requests": AccessRequest.objects.filter(status=AccessRequest.Status.PENDING).count()
        if can_approve else 0,
        "user_roles": sorted(user_roles),
        "can_decide": bool(user_roles & roles.CAN_DECIDE),
        "can_run_forecast": bool(user_roles & roles.CAN_RUN_FORECAST),
        "can_view_audit": bool(user_roles & roles.CAN_VIEW_AUDIT),
        "can_ingest": any(user_roles & allowed for allowed in roles.INGEST_PERMISSIONS.values()),
        "synthetic_data": DataSource.objects.filter(is_synthetic=True).exists(),
        "shadow_mode": settings.PODSS["SHADOW_MODE"],
        "pending_recommendations": Recommendation.objects.filter(status=Recommendation.Status.PENDING).count(),
    }
