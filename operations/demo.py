"""
Public read-only demo: visitors who are not signed in browse the app as a
built-in Viewer account, so reviewers need no login.

Safety gate: the demo is only active while PODSS_PUBLIC_DEMO is on AND every
data source is synthetic. As soon as a real (non-synthetic) source exists the
demo switches itself off, so real operational data is never public.
"""

from django.conf import settings
from django.contrib.auth.models import Group, User

from . import roles
from .models import DataSource

PUBLIC_DEMO_USERNAME = "public-demo"
# Sign-in, sign-up and admin always see the real (anonymous) visitor.
EXCLUDED_PREFIXES = ("/accounts/", "/admin/")


def public_demo_enabled():
    if not settings.PODSS.get("PUBLIC_DEMO"):
        return False
    sources = DataSource.objects.all()
    return sources.exists() and not sources.filter(is_synthetic=False).exists()


def demo_user():
    user, created = User.objects.get_or_create(
        username=PUBLIC_DEMO_USERNAME, defaults={"first_name": "Public", "last_name": "demo"}
    )
    if created:
        user.set_unusable_password()  # nobody can sign in as this account
        user.save()
        user.groups.set([Group.objects.get_or_create(name=roles.VIEWER)[0]])
    return user


class PublicDemoMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.public_demo = False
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
        return self.get_response(request)
