import json
import shutil
import tempfile
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts import roles
from payments.models import Order

from .models import Product, ProductBuild, ProductEdition

MEDIA = tempfile.mkdtemp(prefix="tv-demo-")
WIN_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"


@override_settings(MEDIA_ROOT=MEDIA, UPLOAD_CHUNK_SIZE=4, DOWNLOADS_ACCEL_PREFIX="", DEBUG=True,
                   PAYMENTS_PROVIDER="demo", PAYMENTS_CURRENCY="USD")
class DemoAndSharewareTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_user("boss", password="S3cure-pass!")
        roles.set_role(self.admin, roles.ADMINS)
        self.buyer = User.objects.create_user("buyer", password="S3cure-pass!")
        self.product = Product.objects.create(kind="game", slug="g", title="G", short_description="s",
                                              description="d", price=Decimal("20"))
        self.product.file.save("g-full.zip", ContentFile(b"FULL"))

    def _build(self, os_name, content, edition=ProductBuild.Edition.DEMO):
        b = ProductBuild(product=self.product, os=os_name, edition=edition)
        b.file.save(f"g-{edition}-{os_name}.zip", ContentFile(content))
        return b

    def _content(self, resp):
        self.assertEqual(resp.status_code, 200)
        data = b"".join(resp.streaming_content)
        resp.close()
        return data

    # --- Демо ---

    def test_demo_is_free_for_everyone_full_version_is_not(self):
        self._build("any", b"DEMO")
        self.assertEqual(self._content(self.client.get(reverse("catalog:demo", args=["g"]))), b"DEMO")
        self.assertRedirects(self.client.get(reverse("catalog:download", args=["g"])), self.product.get_absolute_url())
        self.product.refresh_from_db()
        self.assertEqual((self.product.demo_download_count, self.product.download_count), (1, 0))

    def test_demo_per_os(self):
        self._build("windows", b"DW")
        self._build("linux", b"DL")
        self.assertEqual(self._content(self.client.get(reverse("catalog:demo", args=["g"]), HTTP_USER_AGENT=WIN_UA)),
                         b"DW")
        self.assertEqual(self._content(self.client.get(reverse("catalog:demo_os", args=["g", "linux"]))), b"DL")
        self.assertEqual(self.client.get(reverse("catalog:demo_os", args=["g", "macos"])).status_code, 404)

    def test_page_shows_demo_and_buy(self):
        self._build("any", b"DEMO")
        self.product.demo_note = "первые 2 уровня"
        self.product.save()
        self.client.force_login(self.buyer)
        page = self.client.get(self.product.get_absolute_url())
        self.assertContains(page, reverse("catalog:demo_os", args=["g", "any"]))
        self.assertContains(page, "первые 2 уровня")
        self.assertContains(page, 'data-open-dialog="pay-dialog"')
        self.assertNotContains(page, reverse("catalog:download", args=["g"]) + '"')
        # Купил — демо больше не предлагается, есть скачивание полной версии
        Order.objects.create(user=self.buyer, product=self.product, amount=20, currency="USD", provider="demo",
                             status="paid")
        page = self.client.get(self.product.get_absolute_url())
        self.assertNotContains(page, reverse("catalog:demo_os", args=["g", "any"]))
        self.assertContains(page, reverse("catalog:download", args=["g"]))

    def test_demo_without_full_file_is_not_coming_soon(self):
        self.product.file.delete()
        self._build("any", b"DEMO")
        page = self.client.get(self.product.get_absolute_url())
        self.assertContains(page, reverse("catalog:demo_os", args=["g", "any"]))
        self.assertNotContains(page, 'data-open-dialog="pay-dialog"')

    # --- Условно-бесплатный ---

    def test_shareware_downloadable_and_still_purchasable(self):
        self.product.distribution = Product.Distribution.SHAREWARE
        self.product.trial_days = 30
        self.product.save()
        self.assertEqual(self._content(self.client.get(reverse("catalog:download", args=["g"]))), b"FULL")
        self.client.force_login(self.buyer)
        page = self.client.get(self.product.get_absolute_url())
        self.assertContains(page, "30")
        self.assertContains(page, reverse("catalog:download", args=["g"]))
        self.assertContains(page, 'data-open-dialog="pay-dialog"')
        # Оплата лицензии создаёт заказ (раньше «доступный» продукт сразу уводил назад)
        resp = self.client.post(reverse("payments:checkout", args=["g"]))
        self.assertEqual(Order.objects.filter(user=self.buyer).count(), 1)
        self.assertNotEqual(resp.url, self.product.get_absolute_url())
        Order.objects.get().mark_paid("test")
        page = self.client.get(self.product.get_absolute_url())
        self.assertNotContains(page, 'data-open-dialog="pay-dialog"')
        self.assertContains(page, "Куплено")

    def test_demo_button_next_to_full_version(self):
        """Полная версия и демо под Windows, Linux и «все ОС» — демо видно сразу, а не в свёрнутом списке."""
        self.product.distribution = Product.Distribution.SHAREWARE
        self.product.save()
        for os_name in ("windows", "linux"):
            self._build(os_name, b"FULL", ProductBuild.Edition.FULL)
        for os_name in ("any", "windows", "linux"):
            self._build(os_name, b"DEMO")
        for agent, os_name in (("Windows NT 10.0", "windows"), ("X11; Linux x86_64", "linux"), ("Macintosh", "any")):
            with self.subTest(os=os_name):
                page = self.client.get(self.product.get_absolute_url(), headers={"User-Agent": f"Mozilla/5.0 ({agent})"})
                demos = [o["os"] for o in page.context["download_buttons"] if o["demo"]]
                self.assertEqual(demos, [os_name])
                url = reverse("catalog:demo_os", args=["g", os_name])
                self.assertNotIn(url, [o["url"] for o in page.context["other_downloads"]])
                self.assertContains(page, f'href="{url}"', count=2)  # у цены и в блоке внизу страницы

    def test_license_hint_only_for_paid_product_without_license(self):
        self.product.distribution = Product.Distribution.SHAREWARE
        self.product.save()
        self._build("windows", b"DEMO")
        url, text, hint = self.product.get_absolute_url(), "Скачать актуальную версию", "нужна лицензия. Если у вас её нет"
        page = self.client.get(url)
        self.assertContains(page, text)
        self.assertContains(page, hint)
        self.assertEqual([bool(o["hint"]) for o in page.context["download_buttons"]], [True, False])  # у демо — нет
        self.client.force_login(self.buyer)
        Order.objects.create(user=self.buyer, product=self.product, amount=20, currency="USD",
                             provider="demo").mark_paid("test")
        page = self.client.get(url)
        self.assertNotContains(page, text)
        self.assertNotContains(page, hint)
        self.client.logout()
        Product.objects.filter(pk=self.product.pk).update(price=0)
        page = self.client.get(url)
        self.assertContains(page, "⬇ Скачать")
        self.assertNotContains(page, text)
        self.assertNotContains(page, hint)

    def test_buy_button_text(self):
        for kind, distribution, text in (("software", "standard", "Купить программу"), ("software", "shareware", "Купить лицензию"),
                                         ("game", "standard", "Купить")):
            with self.subTest(kind=kind, distribution=distribution):
                Product.objects.filter(pk=self.product.pk).update(kind=kind, distribution=distribution)
                page = self.client.get(self.product.get_absolute_url())
                self.assertContains(page, f"💳 {text}</button>")
        Product.objects.filter(pk=self.product.pk).update(kind="software", distribution="standard")
        ProductEdition.objects.create(product=self.product, name="Pro", price=20)  # продаются лицензии
        self.assertContains(self.client.get(self.product.get_absolute_url()), "💳 Купить лицензию</button>")

    def test_free_product_ignores_shareware(self):
        self.product.price = 0
        self.product.distribution = Product.Distribution.SHAREWARE
        self.product.save()
        self.assertFalse(self.product.is_shareware)

    # --- Панель ---

    def test_dashboard_demo_upload_and_settings(self):
        self.client.force_login(self.admin)
        page = self.client.get(reverse("dashboard:product_edit", args=[self.product.pk]))
        for name in ("demo_any", "demo_windows", "distribution", "trial_days", "demo_note"):
            self.assertContains(page, f'name="{name}"')
        r = self.client.post(reverse("dashboard:upload_create"), json.dumps({"filename": "G-Demo.zip", "size": 4}),
                             content_type="application/json")
        upload_id = r.json()["id"]
        self.client.post(reverse("dashboard:upload_chunk", args=[upload_id]), b"DEMO",
                         content_type="application/octet-stream", HTTP_X_UPLOAD_OFFSET="0")
        data = {"kind": "game", "title": "G", "slug": "g", "genre": "", "short_description": "s",
                "description": "d", "developer": "", "version": "1.0", "release_stage": "release",
                "platform": "windows", "price": "20", "distribution": "shareware", "trial_days": "14",
                "demo_note": "", "changelog": "", "system_requirements": "", "is_published": "on",
                "demo_any_upload": upload_id}
        resp = self.client.post(reverse("dashboard:product_edit", args=[self.product.pk]), data)
        self.assertRedirects(resp, reverse("dashboard:products"))
        self.product.refresh_from_db()
        self.assertTrue(self.product.is_shareware)
        self.assertEqual(self.product.trial_days, 14)
        demo = self.product.builds.get()
        self.assertEqual((demo.edition, demo.os, demo.file.name), ("demo", "any", "downloads/G-Demo.zip"))
