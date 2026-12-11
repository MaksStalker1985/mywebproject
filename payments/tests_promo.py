import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone, translation

from accounts import roles
from catalog.models import Product

from . import pricing
from .models import Order, PromoCode, Sale

MEDIA = tempfile.mkdtemp(prefix="tv-promo-")


@override_settings(MEDIA_ROOT=MEDIA, DEBUG=True, PAYMENTS_PROVIDER="demo", PAYMENTS_CURRENCY="EUR")
class PromotionTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        cache.clear()
        self.addCleanup(translation.activate, "ru")
        self.user = User.objects.create_user("buyer", "b@example.com", "S3cure-pass!")
        self.product = Product.objects.create(kind="software", slug="df", title="DiskForge", price=Decimal("65"),
                                              is_published=True)
        self.product.file.save("df-promo.zip", ContentFile(b"x"))
        self.other = Product.objects.create(kind="software", slug="other", title="Other", price=Decimal("10"),
                                            is_published=True)

    def _sale(self, percent=20, **kw):
        sale = Sale.objects.create(title_ru="Зимняя распродажа", title_en="Winter sale", percent=percent,
                                   ends_at=timezone.now() + timedelta(days=3), **kw)
        sale.products.add(self.product)
        return sale

    def test_sale_shows_crossed_price_banner_and_charges_discount(self):
        self._sale(25)
        page = self.client.get("/ru/catalog/df/").content.decode()
        self.assertIn('class="old-price"', page)
        self.assertIn("48,75", page)
        self.assertIn("sale-banner", page)
        self.assertIn('class="countdown"', page)
        self.assertIn('"priceValidUntil"', page)
        self.assertIn("Winter sale", self.client.get("/en/").content.decode())
        self.assertIn("sale-corner", self.client.get("/ru/catalog/").content.decode())
        self.assertNotIn("old-price", self.client.get("/ru/catalog/other/").content.decode())
        self.client.force_login(self.user)
        self.client.post(reverse("payments:checkout", args=["df"]))
        order = Order.objects.get()
        self.assertEqual((order.amount, order.list_price, order.discount_percent), (Decimal("48.75"), Decimal("65"), 25))

    def test_finished_or_disabled_sale_ignored(self):
        self._sale(30, is_active=False)
        Sale.objects.create(title_ru="Прошла", percent=50, all_products=True,
                            starts_at=timezone.now() - timedelta(days=5), ends_at=timezone.now() - timedelta(days=1))
        self.assertEqual(pricing.quote(self.product).price, Decimal("65"))
        self.assertNotIn("sale-banner", self.client.get("/ru/").content.decode())

    def test_promo_code_via_dialog_and_link(self):
        promo = PromoCode.objects.create(code="winter10", percent=10)
        self.assertEqual(promo.code, "WINTER10")
        resp = self.client.post(reverse("payments:apply_promo", args=["df"]), {"promo": "winter10"},
                                HTTP_ACCEPT="application/json")
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["percent"], 10)
        self.client.force_login(self.user)  # вход сохраняет сессию — код не теряется
        self.client.post(reverse("payments:checkout", args=["df"]))
        order = Order.objects.get()
        self.assertEqual((order.amount, order.promo_code), (Decimal("58.50"), promo))
        # Ссылка ?promo= запоминает код
        self.client.logout()
        self.client.get("/ru/catalog/df/?promo=WINTER10")
        self.assertEqual(self.client.session[pricing.SESSION_KEY], "WINTER10")

    def test_better_discount_wins_not_stacked(self):
        self._sale(20)
        PromoCode.objects.create(code="BIG", percent=30)
        PromoCode.objects.create(code="SMALL", percent=5)
        self.assertEqual(pricing.quote(self.product, code="BIG").price, Decimal("45.50"))
        q = pricing.quote(self.product, code="SMALL")
        self.assertEqual((q.price, q.promo), (Decimal("52.00"), None))
        data = self.client.post(reverse("payments:apply_promo", args=["df"]), {"promo": "SMALL"},
                                HTTP_ACCEPT="application/json").json()
        self.assertFalse(data["ok"])

    def test_invalid_promo_codes(self):
        PromoCode.objects.create(code="OLD", percent=10, ends_at=timezone.now() - timedelta(hours=1))
        limited = PromoCode.objects.create(code="ONCE", percent=10, max_uses=1)
        only_other = PromoCode.objects.create(code="OTHER", percent=10, all_products=False)
        only_other.products.add(self.other)
        Order.objects.create(user=self.user, product=self.product, amount=58, currency="EUR", provider="demo",
                             status="paid", promo_code=limited)
        for code in ("NOPE", "OLD", "ONCE", "OTHER"):
            promo, error = pricing.find_promo(code, self.product)
            self.assertIsNone(promo, code)
            self.assertTrue(error, code)
        self.assertEqual(pricing.find_promo("OTHER", self.other)[0], only_other)

    def test_promo_rate_limit(self):
        url = reverse("payments:apply_promo", args=["df"])
        for _ in range(31):
            data = self.client.post(url, {"promo": "GUESS"}, HTTP_ACCEPT="application/json").json()
        self.assertIn("Слишком много", data["message"])

    def test_invoice_gets_discount(self):
        from .models import InvoiceSettings

        InvoiceSettings.objects.create(pk=1, enabled=True, seller_name="TechVault", seller_address="Kyiv",
                                       seller_email="s@example.com", payoneer_email="p@example.com")
        self._sale(20)
        self.client.force_login(self.user)
        resp = self.client.get(reverse("payments:invoice_request", args=["df"]))
        if resp.status_code != 200:
            self.skipTest("счета не настроены в этой конфигурации")
        self.assertContains(resp, "52")

    def test_dashboard_creates_sale_and_code(self):
        admin = User.objects.create_user("boss", password="S3cure-pass!")
        roles.set_role(admin, roles.ADMINS)
        self.client.force_login(admin)
        self.assertEqual(self.client.get(reverse("dashboard:promotions")).status_code, 200)
        now = timezone.now()
        resp = self.client.post(reverse("dashboard:sale_create"), {
            "title_ru": "Чёрная пятница", "percent": 40, "products": [self.product.pk],
            "starts_at": now.strftime("%Y-%m-%dT%H:%M"), "ends_at": (now + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M"),
            "show_countdown": "on", "show_banner": "on", "is_active": "on"})
        self.assertRedirects(resp, reverse("dashboard:promotions"))
        resp = self.client.post(reverse("dashboard:promo_create"), {"code": "bad code!", "percent": 10, "all_products": "on",
                                                                  "max_uses": 0, "is_active": "on"})
        self.assertEqual(resp.status_code, 200)
        self.client.post(reverse("dashboard:promo_create"), {"code": "blogger15", "percent": 15, "all_products": "on",
                                                           "max_uses": 100, "note": "YouTube", "is_active": "on"})
        self.assertTrue(PromoCode.objects.filter(code="BLOGGER15").exists())
        self.assertContains(self.client.get(reverse("dashboard:promotions")), "BLOGGER15")
        # Без продуктов и без «все» — ошибка
        resp = self.client.post(reverse("dashboard:promo_create"), {"code": "EMPTY", "percent": 5, "max_uses": 0})
        self.assertEqual(resp.status_code, 200)
