import datetime

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import translation

from accounts import roles

from .festive import calendar_effect, orthodox_easter, western_easter
from .models import HomeSettings


class FestiveTests(TestCase):
    def setUp(self):
        self.addCleanup(translation.activate, "ru")

    def test_easter_dates(self):
        self.assertEqual(western_easter(2026), datetime.date(2026, 4, 5))
        self.assertEqual(orthodox_easter(2026), datetime.date(2026, 4, 12))
        self.assertEqual(western_easter(2027), datetime.date(2027, 3, 28))
        self.assertEqual(orthodox_easter(2027), datetime.date(2027, 5, 2))

    def test_calendar(self):
        d = datetime.date
        self.assertEqual(calendar_effect(d(2026, 12, 24)), "christmas")
        self.assertEqual(calendar_effect(d(2027, 1, 7)), "christmas")
        self.assertEqual(calendar_effect(d(2027, 2, 14)), "valentine")
        self.assertEqual(calendar_effect(d(2027, 4, 30)), "easter")
        self.assertEqual(calendar_effect(d(2026, 10, 31)), "halloween")
        self.assertEqual(calendar_effect(d(2026, 7, 1)), "")

    def test_effect_on_pages_and_scope(self):
        self.assertNotIn("data-festive", self.client.get("/ru/").content.decode())
        HomeSettings(festive_effect="confetti", festive_intensity="high").save()
        home = self.client.get("/ru/").content.decode()
        self.assertIn('data-festive="confetti"', home)
        self.assertIn("js/festive.js", home)
        self.assertIn('data-festive="confetti"', self.client.get("/ru/catalog/").content.decode())
        s = HomeSettings.load()
        s.festive_scope = "home"
        s.save()
        self.assertIn('data-festive="confetti"', self.client.get("/ru/").content.decode())
        self.assertNotIn("data-festive", self.client.get("/ru/catalog/").content.decode())
        s.festive_end = datetime.date(2000, 1, 1)
        s.save()
        self.assertNotIn("data-festive", self.client.get("/ru/").content.decode())

    def test_dashboard(self):
        admin = User.objects.create_user("boss", password="S3cure-pass!")
        roles.set_role(admin, roles.ADMINS)
        self.client.force_login(admin)
        url = reverse("dashboard:festive")
        self.assertEqual(self.client.get(url).status_code, 200)
        resp = self.client.post(url, {"festive_effect": "christmas", "festive_scope": "all", "festive_intensity": "normal"})
        self.assertRedirects(resp, url)
        self.assertEqual(HomeSettings.load().festive_effect, "christmas")
        self.assertIn("festive-christmas", self.client.get("/ru/").content.decode())
        # Настройки главной не сбрасывают праздничный эффект
        self.client.post(reverse("dashboard:home_settings"), {"show_stats": "on", "show_featured": "on",
                                                              "show_latest": "on", "show_forum": "on"})
        self.assertEqual(HomeSettings.load().festive_effect, "christmas")
