from datetime import timedelta

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from operations import roles
from operations.models import Recommendation
from operations.services import forecasting

from . import factories as f
from .test_forecasting import PODSS

PASSWORD = "pw-for-tests-123"


@override_settings(PODSS=PODSS)
class ViewTests(TestCase):
    def setUp(self):
        self.src = f.source(is_synthetic=True)
        self.t = f.terminal()
        now = timezone.now()
        f.status(self.t, self.src, observed_at=now)
        start = timezone.localtime(now).replace(minute=0, second=0, microsecond=0) + timedelta(hours=8)
        for _ in range(120):
            f.appointment(self.t, self.src, start, f.cargo(self.t, self.src))
        forecasting.run_forecast(self.t)
        self.rec = Recommendation.objects.filter(status="pending").first()
        self.planner = f.user("planner", roles.PLANNER)
        self.viewer = f.user("viewer", roles.VIEWER)
        self.dispatcher = f.user("dispatcher", roles.DISPATCHER)

    def login(self, user):
        self.client.login(username=user.username, password=PASSWORD)

    def test_anonymous_sees_landing_and_login_wall_when_demo_off(self):
        r = self.client.get(reverse("operations:home"))
        self.assertEqual(r.status_code, 200)
        self.assertTemplateUsed(r, "operations/landing.html")
        self.assertNotContains(r, self.t.name)  # no operational data on the public page
        for name in ("dashboard", "recommendation_list", "cargo_list", "kpis"):
            self.assertEqual(self.client.get(reverse(f"operations:{name}")).status_code, 302)

    def test_signed_in_user_skips_landing(self):
        self.login(self.planner)
        self.assertRedirects(self.client.get(reverse("operations:home")), reverse("operations:dashboard"))

    def test_all_pages_render_for_planner(self):
        self.login(self.planner)
        for name, args in [
            ("dashboard", []), ("recommendation_list", []), ("recommendation_detail", [self.rec.pk]),
            ("forecast_detail", [self.rec.forecast.pk]), ("vessel_list", []), ("cargo_list", []),
            ("appointment_list", []), ("kpis", []), ("data_quality", []), ("ingest", []), ("audit_log", []),
            ("about", []),
        ]:
            r = self.client.get(reverse(f"operations:{name}", args=args))
            self.assertEqual(r.status_code, 200, name)
        r = self.client.get(reverse("operations:dashboard"))
        self.assertContains(r, "synthetic data")
        self.assertContains(r, "Refresh forecast")

    def test_planner_can_decide_via_form(self):
        self.login(self.planner)
        r = self.client.post(reverse("operations:recommendation_detail", args=[self.rec.pk]),
                             {"decision": "reject", "reason": "Testing", "changes": []})
        self.assertEqual(r.status_code, 302)
        self.rec.refresh_from_db()
        self.assertEqual(self.rec.status, "rejected")

    def test_planner_edits_via_form(self):
        self.login(self.planner)
        rec = Recommendation.objects.filter(status="pending").exclude(proposed_changes=[]).first()
        keep = str(rec.proposed_changes[0]["appointment_id"])
        r = self.client.get(reverse("operations:recommendation_detail", args=[rec.pk]))
        self.assertContains(r, f'form="decision-form" name="changes" value="{keep}"')
        self.client.post(reverse("operations:recommendation_detail", args=[rec.pk]),
                         {"decision": "accept", "reason": "One slot only", "changes": [keep]})
        rec.refresh_from_db()
        self.assertEqual(rec.status, "edited" if len(rec.proposed_changes) > 1 else "accepted")
        self.assertEqual([str(c["appointment_id"]) for c in rec.applied_changes], [keep])

    def test_viewer_cannot_decide(self):
        self.login(self.viewer)
        r = self.client.get(reverse("operations:recommendation_detail", args=[self.rec.pk]))
        self.assertNotContains(r, "Record decision")
        self.client.post(reverse("operations:recommendation_detail", args=[self.rec.pk]),
                         {"decision": "accept", "reason": "sneaky"})
        self.rec.refresh_from_db()
        self.assertEqual(self.rec.status, "pending")

    def test_role_restrictions(self):
        self.login(self.dispatcher)
        self.assertEqual(self.client.get(reverse("operations:audit_log")).status_code, 403)
        self.assertEqual(self.client.post(reverse("operations:run_forecast")).status_code, 403)
        r = self.client.get(reverse("operations:ingest"))
        self.assertEqual(list(dict(r.context["form"].fields["dataset"].choices)), ["appointments"])
        self.login(self.viewer)
        self.assertEqual(self.client.get(reverse("operations:ingest")).status_code, 302)

    def test_planner_runs_forecast(self):
        self.login(self.planner)
        r = self.client.post(reverse("operations:run_forecast"))
        self.assertEqual(r.status_code, 302)
        self.rec.refresh_from_db()
        self.assertEqual(self.rec.status, "superseded")


@override_settings(PODSS={**PODSS, "PUBLIC_DEMO": True})
class PublicDemoTests(TestCase):
    def setUp(self):
        self.src = f.source(is_synthetic=True)
        self.t = f.terminal()
        now = timezone.now()
        f.status(self.t, self.src, observed_at=now)
        start = timezone.localtime(now).replace(minute=0, second=0, microsecond=0) + timedelta(hours=8)
        for _ in range(120):
            f.appointment(self.t, self.src, start, f.cargo(self.t, self.src))
        forecasting.run_forecast(self.t)
        self.rec = Recommendation.objects.filter(status="pending").first()

    def test_anonymous_can_browse_every_read_page(self):
        r = self.client.get(reverse("operations:home"))
        self.assertContains(r, "Explore the live demo")
        for name, args in [
            ("dashboard", []), ("recommendation_list", []), ("recommendation_detail", [self.rec.pk]),
            ("forecast_detail", [self.rec.forecast.pk]), ("vessel_list", []), ("cargo_list", []),
            ("appointment_list", []), ("kpis", []), ("data_quality", []), ("about", []),
        ]:
            r = self.client.get(reverse(f"operations:{name}", args=args))
            self.assertEqual(r.status_code, 200, name)
        r = self.client.get(reverse("operations:dashboard"))
        self.assertContains(r, "Public demo - read-only")
        self.assertNotContains(r, "Refresh forecast")
        self.assertNotContains(r, "Sign out")

    def test_anonymous_cannot_change_anything(self):
        self.assertEqual(self.client.post(reverse("operations:run_forecast")).status_code, 403)
        self.client.post(reverse("operations:recommendation_detail", args=[self.rec.pk]),
                         {"decision": "accept", "reason": "drive-by"})
        self.rec.refresh_from_db()
        self.assertEqual(self.rec.status, "pending")
        self.assertNotContains(self.client.get(reverse("operations:recommendation_detail", args=[self.rec.pk])),
                               "Record decision")
        self.assertEqual(self.client.get(reverse("operations:ingest")).status_code, 302)
        self.assertEqual(self.client.get(reverse("operations:audit_log")).status_code, 403)
        self.assertEqual(self.client.get(reverse("operations:access_request_list")).status_code, 403)

    def test_login_and_signup_still_reachable(self):
        self.assertContains(self.client.get(reverse("login")), "Sign in")
        self.assertEqual(self.client.get(reverse("signup")).status_code, 200)

    def test_demo_switches_off_when_real_data_exists(self):
        f.source(is_synthetic=False)
        self.assertEqual(self.client.get(reverse("operations:dashboard")).status_code, 302)
        self.assertNotContains(self.client.get(reverse("operations:home")), "Explore the live demo")

    def test_demo_account_cannot_sign_in(self):
        self.client.get(reverse("operations:dashboard"))
        from django.contrib.auth.models import User
        from operations.demo import PUBLIC_DEMO_USERNAME
        user = User.objects.get(username=PUBLIC_DEMO_USERNAME)
        self.assertFalse(user.has_usable_password())
        self.assertEqual(roles.user_roles(user), {roles.VIEWER})


@override_settings(PODSS={**PODSS, "PUBLIC_DEMO": False})
class PublicDemoSwitchTests(TestCase):
    def test_switch_off_requires_login(self):
        f.source(is_synthetic=True)
        f.terminal()
        self.assertEqual(self.client.get(reverse("operations:dashboard")).status_code, 302)
