from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from operations import roles
from operations.models import AccessRequest, AuditLog
from operations.services import access

from . import factories as f

PASSWORD = "Harbour-Lights-2026"


def signup_data(**overrides):
    data = {
        "first_name": "Ada", "last_name": "Obi", "email": "ada@haulage.example", "phone": "",
        "organisation": "Coastline Haulage", "job_title": "Dispatch lead",
        "requested_role": roles.DISPATCHER, "justification": "I schedule our trucks to the terminal.",
        "username": "ada", "password1": PASSWORD, "password2": PASSWORD,
    }
    data.update(overrides)
    return data


class SignUpTests(TestCase):
    def test_signup_creates_inactive_user_with_no_role(self):
        r = self.client.post(reverse("signup"), signup_data())
        self.assertRedirects(r, reverse("signup_done"))
        user = User.objects.get(username="ada")
        self.assertFalse(user.is_active)
        self.assertFalse(user.groups.exists())
        self.assertEqual(user.access_request.status, AccessRequest.Status.PENDING)
        self.assertEqual(user.access_request.requested_role, roles.DISPATCHER)
        self.assertTrue(AuditLog.objects.filter(action="access.requested").exists())

    def test_pending_user_cannot_sign_in_and_is_told_why(self):
        self.client.post(reverse("signup"), signup_data())
        r = self.client.post(reverse("login"), {"username": "ada", "password": PASSWORD})
        self.assertContains(r, "awaiting approval")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_wrong_password_gives_generic_error(self):
        self.client.post(reverse("signup"), signup_data())
        r = self.client.post(reverse("login"), {"username": "ada", "password": "wrong-password-1"})
        self.assertNotContains(r, "awaiting approval")

    def test_duplicate_email_rejected(self):
        self.client.post(reverse("signup"), signup_data())
        r = self.client.post(reverse("signup"), signup_data(username="ada2", email="ADA@haulage.example"))
        self.assertContains(r, "already exists")
        self.assertEqual(User.objects.count(), 1)

    def test_login_page_links_to_signup(self):
        self.assertContains(self.client.get(reverse("login")), reverse("signup"))


class ReviewTests(TestCase):
    def setUp(self):
        self.client.post(reverse("signup"), signup_data())
        self.req = AccessRequest.objects.get()
        self.admin = f.user("dataadmin", roles.DATA_ADMIN)

    def test_approve_activates_and_assigns_role(self):
        access.review(self.req, self.admin, "approve", roles.DISPATCHER, "Known haulier.")
        user = User.objects.get(username="ada")
        self.assertTrue(user.is_active)
        self.assertEqual(roles.user_roles(user), {roles.DISPATCHER})
        self.assertTrue(self.client.login(username="ada", password=PASSWORD))
        self.assertTrue(AuditLog.objects.filter(action="access.approved").exists())

    def test_approver_can_grant_a_different_smaller_role(self):
        access.review(self.req, self.admin, "approve", roles.VIEWER)
        self.req.refresh_from_db()
        self.assertEqual(self.req.granted_role, roles.VIEWER)

    def test_reject_keeps_user_inactive_and_needs_reason(self):
        with self.assertRaises(access.AccessError):
            access.review(self.req, self.admin, "reject", note="")
        access.review(self.req, self.admin, "reject", note="Not a registered haulier.")
        self.assertFalse(User.objects.get(username="ada").is_active)
        r = self.client.post(reverse("login"), {"username": "ada", "password": PASSWORD})
        self.assertContains(r, "not active")

    def test_data_admin_cannot_grant_data_admin(self):
        with self.assertRaises(access.AccessError):
            access.review(self.req, self.admin, "approve", roles.DATA_ADMIN)
        superuser = User.objects.create_superuser("root", password=PASSWORD)
        access.review(self.req, superuser, "approve", roles.DATA_ADMIN)

    def test_cannot_review_twice(self):
        access.review(self.req, self.admin, "approve", roles.DISPATCHER)
        with self.assertRaises(access.AccessError):
            access.review(self.req, self.admin, "reject", note="oops")

    def test_only_data_admin_sees_requests(self):
        planner = f.user("planner", roles.PLANNER)
        self.client.login(username=planner.username, password="pw-for-tests-123")
        self.assertEqual(self.client.get(reverse("operations:access_request_list")).status_code, 403)
        self.client.login(username=self.admin.username, password="pw-for-tests-123")
        r = self.client.get(reverse("operations:access_request_list"))
        self.assertContains(r, "Coastline Haulage")
        self.assertContains(self.client.get(reverse("operations:dashboard")), "Access requests")

    def test_review_via_form(self):
        self.client.login(username=self.admin.username, password="pw-for-tests-123")
        url = reverse("operations:access_request_review", args=[self.req.pk])
        r = self.client.get(url)
        self.assertNotContains(r, f'value="{roles.DATA_ADMIN}"')
        r = self.client.post(url, {"decision": "approve", "role": roles.DISPATCHER, "note": ""})
        self.assertRedirects(r, reverse("operations:access_request_list"))
        self.assertTrue(User.objects.get(username="ada").is_active)


class ReviewerAccountTests(TestCase):
    def test_reviewer_is_read_only_viewer(self):
        from django.core.management import call_command
        from io import StringIO
        call_command("ensure_reviewer", password=PASSWORD, stdout=StringIO())
        user = User.objects.get(username="reviewer")
        self.assertTrue(user.is_active)
        self.assertFalse(user.is_staff)
        self.assertEqual(roles.user_roles(user), {roles.VIEWER})
        self.client.login(username="reviewer", password=PASSWORD)
        self.assertEqual(self.client.get(reverse("operations:audit_log")).status_code, 403)
        self.assertEqual(self.client.post(reverse("operations:run_forecast")).status_code, 403)
        self.assertEqual(self.client.get(reverse("operations:ingest")).status_code, 302)

    def test_rerun_updates_password(self):
        from django.core.management import call_command
        from io import StringIO
        call_command("ensure_reviewer", password=PASSWORD, stdout=StringIO())
        call_command("ensure_reviewer", password="New-Reviewer-Pass-1", stdout=StringIO())
        self.assertEqual(User.objects.filter(username="reviewer").count(), 1)
        self.assertTrue(self.client.login(username="reviewer", password="New-Reviewer-Pass-1"))
