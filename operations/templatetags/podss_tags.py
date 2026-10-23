from django import template
from django.utils import timezone
from django.utils.dateparse import parse_datetime

register = template.Library()


@register.filter
def isodt(value):
    """Parse an ISO datetime string (as stored in JSON fields) into local time."""
    if not value:
        return None
    dt = parse_datetime(value)
    return timezone.localtime(dt) if dt and timezone.is_aware(dt) else dt
