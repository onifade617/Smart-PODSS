from ..models import AuditLog


def record(action, user=None, obj=None, **details):
    """Append an audit entry. `obj` may be a model instance."""
    return AuditLog.objects.create(
        user=user if user is not None and user.is_authenticated else None,
        action=action,
        object_type=obj.__class__.__name__ if obj is not None else "",
        object_id=str(obj.pk) if obj is not None else "",
        details=details,
    )
