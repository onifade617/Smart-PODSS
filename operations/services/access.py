"""Approve or reject self-service access requests."""

from django.contrib.auth.models import Group
from django.db import transaction
from django.utils import timezone

from .. import roles
from ..models import AccessRequest
from . import audit


class AccessError(Exception):
    pass


@transaction.atomic
def review(access_request, reviewer, decision, role=None, note=""):
    req = AccessRequest.objects.select_for_update().select_related("user").get(pk=access_request.pk)
    if req.status != AccessRequest.Status.PENDING:
        raise AccessError(f"This request is already {req.get_status_display().lower()}.")
    if req.user_id == reviewer.pk:
        raise AccessError("You cannot review your own access request.")
    if decision == "approve":
        if role not in roles.grantable_roles(reviewer):
            raise AccessError(f"You are not allowed to grant the '{role}' role.")
        req.user.is_active = True
        req.user.save(update_fields=["is_active"])
        req.user.groups.set([Group.objects.get_or_create(name=role)[0]])
        req.status = AccessRequest.Status.APPROVED
        req.granted_role = role
    elif decision == "reject":
        if not note.strip():
            raise AccessError("A reason is required when rejecting.")
        req.status = AccessRequest.Status.REJECTED
    else:
        raise AccessError(f"Unknown decision '{decision}'.")
    req.reviewed_by = reviewer
    req.reviewed_at = timezone.now()
    req.review_note = note.strip()
    req.save()
    audit.record(f"access.{req.status}", user=reviewer, obj=req, username=req.user.username,
                 requested_role=req.requested_role, granted_role=req.granted_role, note=req.review_note)
    return req
