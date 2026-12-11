import shutil
import tempfile
from decimal import Decimal

from django.contrib.auth.models import User
from django.core import mail
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from accounts import roles
from catalog.models import Product
from news.models import Campaign, Delivery, News, Subscriber
from payments.models import Order

from .models import MarketingSettings

MEDIA = tempfile.mkdtemp(prefix="tv-mkt-")


@override_settings(MEDIA_ROOT=MEDIA, DEBUG=True, PAYMENTS_PROVIDER="demo", PAYMENTS_CURRENCY="EUR")
class MarketingTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.addCleanup(translation.activate, "ru")
        self.product = Product.objects.create(kind="software", slug="df", title="DiskForge", price=Decimal("65"),
                                              is_published=True)
        self.product.file.save("df-mkt.zip", ContentFile(b"x"))
        self.admin = User.objects.create_user("boss", "boss@example.com", "S3cure-pass!")
        roles.set_role(self.admin, roles.ADMINS)

    def test_utm_saved_on_order_and_report(self):
        self.client.get("/ru/catalog/df/?utm_source=YouTube&utm_medium=video&utm_campaign=df-2-3")
        buyer = User.objects.create_user("buyer", "b@example.com", "S3cure-pass!")
        self.client.force_login(buyer)
        self.client.get("/ru/catalog/df/", HTTP_REFERER="https://reddit.com/r/x")  # метка не перезаписывается
        self.client.post(reverse("payments:checkout", args=["df"]))
        order = Order.objects.get()
        self.assertEqual((order.utm_source, order.utm_medium, order.utm_campaign), ("YouTube", "video", "df-2-3"))
        order.mark_paid("x")
        self.client.force_login(self.admin)
        page = self.client.get(reverse("dashboard:marketing")).content.decode()
        self.assertIn("YouTube", page)
        self.assertIn("df-2-3", page)

    def test_referrer_attribution_and_subscriber_source(self):
        self.client.get("/ru/", HTTP_REFERER="https://www.reddit.com/r/software/")
        self.client.post(reverse("news:subscribe"), {"email": "fan@example.com"})
        self.assertEqual(Subscriber.objects.get().source, "reddit.com")
        # Переходы внутри сайта источником не считаются
        c = self.client_class()
        c.get("/ru/", HTTP_REFERER="http://testserver/ru/catalog/")
        self.assertNotIn("attribution", c.session)

    def test_analytics_snippet_and_staff_excluded(self):
        self.assertNotIn("plausible", self.client.get("/ru/").content.decode())
        MarketingSettings(analytics="plausible", analytics_domain="techvault.tech", google_verification="abc123").save()
        page = self.client.get("/ru/").content.decode()
        self.assertIn('data-domain="techvault.tech" src="https://plausible.io/js/script.js"', page)
        self.assertIn('name="google-site-verification" content="abc123"', page)
        self.client.force_login(self.admin)
        self.assertNotIn("plausible.io", self.client.get("/ru/").content.decode())
        s = MarketingSettings.load()
        s.analytics, s.analytics_site_id = "umami", "1b2c-3d"
        s.save()
        self.client.logout()
        self.assertIn('data-website-id="1b2c-3d" src="https://cloud.umami.is/script.js"',
                      self.client.get("/ru/").content.decode())

    def test_marketing_form_validation(self):
        self.client.force_login(self.admin)
        url = reverse("dashboard:marketing")
        resp = self.client.post(url, {"analytics": "plausible", "analytics_domain": ""})
        self.assertEqual(resp.status_code, 200)
        resp = self.client.post(url, {"analytics": "umami", "analytics_site_id": '"><script>'})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(MarketingSettings.objects.exists())
        self.assertRedirects(self.client.post(url, {"analytics": "plausible", "analytics_domain": "techvault.tech"}), url)
        self.assertEqual(MarketingSettings.load().analytics_domain, "techvault.tech")

    def test_structured_data(self):
        self.assertIn('"SearchAction"', self.client.get("/ru/").content.decode())
        News.objects.create(slug="df-23", title_ru="DiskForge 2.3", excerpt_ru="Новая версия", tag="update")
        page = self.client.get("/ru/news/df-23/").content.decode()
        self.assertIn('"BlogPosting"', page)
        self.assertIn('property="og:type" content="article"', page)


class CampaignTests(TestCase):
    def setUp(self):
        self.addCleanup(translation.activate, "ru")
        self.admin = User.objects.create_user("boss", "boss@example.com", "S3cure-pass!")
        roles.set_role(self.admin, roles.ADMINS)
        self.client.force_login(self.admin)
        Subscriber.objects.create(email="ru@example.com", language="ru", confirmed=True)
        Subscriber.objects.create(email="en@example.com", language="en", confirmed=True)
        Subscriber.objects.create(email="wait@example.com", language="ru", confirmed=False)
        self.news = News.objects.create(slug="df-23", title_ru="DiskForge 2.3 вышел", title_en="DiskForge 2.3 is out",
                                        excerpt_ru="Быстрее клонирование", tag="update")

    def test_campaign_from_news_and_send(self):
        page = self.client.get(reverse("dashboard:campaign_create") + f"?news={self.news.pk}").content.decode()
        self.assertIn("DiskForge 2.3 is out", page)
        self.assertIn("/news/df-23/", page)
        resp = self.client.post(reverse("dashboard:campaign_create"), {
            "subject_ru": "DiskForge 2.3 вышел", "subject_en": "DiskForge 2.3 is out", "body_ru": "Быстрее клонирование",
            "body_en": "Faster cloning", "button_text_ru": "Читать", "button_text_en": "Read",
            "button_url": "/news/df-23/", "slug": "df-23", "news": self.news.pk})
        campaign = Campaign.objects.get()
        self.assertRedirects(resp, reverse("dashboard:campaign", args=[campaign.pk]))
        self.assertContains(self.client.get(reverse("dashboard:campaign", args=[campaign.pk]) + "?lang=en"), "Faster cloning")

        url = reverse("dashboard:campaign", args=[campaign.pk])
        self.client.post(url, {"test": "1"})
        self.assertEqual([m.to for m in mail.outbox], [["boss@example.com"], ["boss@example.com"]])
        mail.outbox.clear()
        self.client.post(url, {"send": "1"})  # без подтверждения — не отправляет
        self.assertEqual(len(mail.outbox), 0)
        self.client.post(url, {"send": "1", "confirm": "yes"})
        by_to = {m.to[0]: m for m in mail.outbox}
        self.assertEqual(set(by_to), {"ru@example.com", "en@example.com"})
        en = by_to["en@example.com"]
        self.assertEqual(en.subject, "DiskForge 2.3 is out")
        self.assertIn("http://testserver/en/news/df-23/?utm_source=newsletter&utm_medium=email&utm_campaign=df-23", en.body)
        self.assertIn("/en/news/unsubscribe/", en.extra_headers["List-Unsubscribe"])
        self.assertIn("text/html", en.alternatives[0][1])
        campaign.refresh_from_db()
        self.assertIsNotNone(campaign.sent_at)
        # Повторное нажатие никому не шлёт второй раз
        mail.outbox.clear()
        self.client.post(url, {"send": "1", "confirm": "yes"})
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(Delivery.objects.count(), 2)

    def test_batches(self):
        from news import campaigns

        campaign = Campaign.objects.create(slug="x", subject_ru="Тема", body_ru="Текст")
        for i in range(5):
            Subscriber.objects.create(email=f"s{i}@example.com", confirmed=True)
        self.assertEqual(campaigns.send_batch(campaign, "http://testserver", limit=4), (4, 0, 3))
        self.assertIsNone(Campaign.objects.get().sent_at)
        self.assertEqual(campaigns.send_batch(campaign, "http://testserver", limit=4), (3, 0, 0))
        self.assertIsNotNone(Campaign.objects.get().sent_at)

    def test_staff_only(self):
        self.client.logout()
        self.assertNotEqual(self.client.get(reverse("dashboard:campaigns")).status_code, 200)
        self.assertNotEqual(self.client.get(reverse("dashboard:marketing")).status_code, 200)
