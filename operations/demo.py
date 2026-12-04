"""
Public read-only demo: visitors who are not signed in browse the app as a
built-in Viewer account, so reviewers need no login.

Safety gate: the demo is only active while PODSS_PUBLIC_DEMO is on AND every
data source is synthetic. As soon as a real (non-synthetic) source exists the
demo switches itself off, so real operational data is never public.
"""

import logging

from django.conf import settings
from django.contrib.auth.models import Group, User

from . import roles
from .models import DataSource

logger = logging.getLogger(__name__)

PUBLIC_DEMO_USERNAME = "public-demo"
# Sign-in, sign-up and admin always see the real (anonymous) visitor.
EXCLUDED_PREFIXES = ("/accounts/", "/admin/")


def public_demo_enabled():
    if not settings.PODSS.get("PUBLIC_DEMO"):
        return False
    try:
        sources = DataSource.objects.all()
        return sources.exists() and not sources.filter(is_synthetic=False).exists()
    except Exception:
        logger.exception("public_demo_enabled: database check failed; demo disabled for this request")
        return False


def demo_user():
    user, created = User.objects.get_or_create(
        username=PUBLIC_DEMO_USERNAME, defaults={"first_name": "Public", "last_name": "demo"}
    )
    if created:
        user.set_unusable_password()  # nobody can sign in as this account
        user.save()
    viewer_group, _ = Group.objects.get_or_create(name=roles.VIEWER)
    # Repair group assignment if it was ever lost (e.g. after a wipe + re-seed).
    if not user.groups.filter(pk=viewer_group.pk).exists():
        user.groups.set([viewer_group])
    return user


class PublicDemoMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.public_demo = False
        try:
            if (
                not request.user.is_authenticated
                and not request.path.startswith(EXCLUDED_PREFIXES)
                and public_demo_enabled()
            ):
                user = demo_user()
                # Never let the shared account carry more than read-only rights.
                if not (user.is_staff or user.is_superuser) and roles.user_roles(user) == {roles.VIEWER}:
                    request.user = user
                    request.public_demo = True
        except Exception:
            logger.exception("PublicDemoMiddleware: unexpected error; continuing as anonymous visitor")
        return self.get_response(request)
