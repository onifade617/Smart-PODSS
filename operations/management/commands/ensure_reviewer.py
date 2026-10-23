"""
Create or update a read-only account for external reviewers (e.g. programme
assessors). It has the Viewer role only: it can look at everything but cannot
upload data, run forecasts, decide on recommendations or approve users.
"""

import os

from django.contrib.auth.models import Group, User
from django.core.management.base import BaseCommand, CommandError

from operations import roles
from operations.services import audit


class Command(BaseCommand):
    help = "Create or update the read-only reviewer account (Viewer role)."

    def add_arguments(self, parser):
        parser.add_argument("--username", default=os.environ.get("PODSS_REVIEWER_USERNAME", "reviewer"))
        parser.add_argument("--password", default=os.environ.get("PODSS_REVIEWER_PASSWORD"),
                            help="Defaults to the PODSS_REVIEWER_PASSWORD environment variable.")

    def handle(self, *args, username, password, **opts):
        if not password:
            raise CommandError("Give --password or set PODSS_REVIEWER_PASSWORD.")
        user, created = User.objects.get_or_create(username=username)
        if user.is_staff or user.is_superuser:
            raise CommandError(f"'{username}' is a staff account; choose another reviewer username.")
        user.first_name, user.last_name = "Programme", "Reviewer"
        user.is_active = True
        user.set_password(password)
        user.save()
        user.groups.set([Group.objects.get_or_create(name=roles.VIEWER)[0]])
        audit.record("access.reviewer_account", obj=user, username=username, created=created, role=roles.VIEWER)
        self.stdout.write(self.style.SUCCESS(
            f"Reviewer account '{username}' {'created' if created else 'updated'} (read-only Viewer role)."))
