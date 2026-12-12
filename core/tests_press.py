import io
import shutil
import tempfile
import zipfile
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.utils import timezone, translation

from catalog.models import LicenseTerm, Product, ProductImage
from payments.models import InvoiceSettings, Order, Sale

from .models import ContactMessage, PressKitSettings

MEDIA = tempfile.mkdtemp(prefix="tv-press-")


@override_settings(MEDIA_ROOT=MEDIA, DEBUG=True, PAYMENTS_PROVIDER="demo", PAYMENTS_CURRENCY="EUR")
class PricingAndPressTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.addCleanup(translation.activate, "ru")
        InvoiceSettings.objects.create(pk=1, enabled=True, payoneer_email="p@example.com")
        self.paid = Product.objects.create(kind="software", slug="df", title="DiskForge", price=Decimal("65"),
                                           is_published=True, version="2.2",
                                           license_term=LicenseTerm.objects.get(period=""))
        self.paid.file.save("df-press.zip", ContentFile(b"x"))
        self.free = Product.objects.create(kind="game", slug="sea", title="Sea Game", price=0, is_published=True)
        self.hidden = Product.objects.create(kind="game", slug="wip", title="Hidden Thing", price=Decimal("5"),
                                             is_published=False)

    def test_pricing_lists_paid_and_free(self):
        page = self.client.get("/ru/pricing/").content.decode()
        self.assertIn("DiskForge", page)
        self.assertIn("65 EUR", page.replace("<strong>", "").replace("</strong> <span>", " "))
        self.assertIn("/ru/catalog/df/?buy=1", page)
        self.assertIn("Лицензия: бессрочная", page)
        self.assertIn("Sea Game", page)
        self.assertNotIn("Hidden Thing", page)
        self.assertIn('href="/ru/pricing/"', page)  # ссылка в меню

    def test_pricing_shows_sale_and_owned(self):
        now = timezone.now()
        Sale.objects.create(title_ru="Зимняя", percent=20, starts_at=now - timedelta(hours=1),
                            ends_at=now + timedelta(days=1), all_products=True)
        page = self.client.get("/ru/pricing/").content.decode()
        self.assertIn("−20%", page)
        self.assertIn("<strong>52</strong>", page)
        user = User.objects.create_user("buyer", "b@example.com", "S3cure-pass!")
        Order.objects.create(user=user, product=self.paid, amount=Decimal("65"), status="paid")
        self.client.force_login(user)
        page = self.client.get("/ru/pricing/").content.decode()
        self.assertNotIn("?buy=1", page)
        self.assertIn("Уже у вас", page)

    def test_press_page_and_toggle(self):
        page = self.client.get("/ru/press/").content.decode()
        self.assertIn("DiskForge", page)
        self.assertIn("/ru/press/df.zip", page)
        self.assertIn("?topic=press", page)
        self.assertIn('href="/ru/press/"', self.client.get("/ru/").content.decode())
        PressKitSettings.objects.create(enabled=False)
        self.assertEqual(self.client.get("/ru/press/").status_code, 404)
        self.assertEqual(self.client.get("/ru/press/df.zip").status_code, 404)
        self.assertNotIn('href="/ru/press/"', self.client.get("/ru/").content.decode())

    def test_press_zip_contents(self):
        self.paid.cover.save("cover.png", ContentFile(b"PNGDATA"))
        ProductImage.objects.create(product=self.paid, image=ContentFile(b"IMG1", name="a.webp"),
                                    thumb=ContentFile(b"T", name="a_t.webp"))
        response = self.client.get("/ru/press/df.zip")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/zip")
        self.assertIn("df-press-kit.zip", response["Content-Disposition"])
        zf = zipfile.ZipFile(io.BytesIO(b"".join(response.streaming_content)))
        self.assertEqual(sorted(zf.namelist()), ["cover.png", "factsheet.txt", "screenshots/01.webp"])
        self.assertEqual(zf.read("screenshots/01.webp"), b"IMG1")
        facts = zf.read("factsheet.txt").decode()
        self.assertIn("Версия: 2.2", facts)
        self.assertIn("http://testserver/ru/catalog/df/", facts)
        self.assertEqual(self.client.get("/ru/press/wip.zip").status_code, 404)

    def test_press_topic_prefills_contact(self):
        page = self.client.get("/ru/contact/?topic=press").content.decode()
        self.assertIn("Я готовлю обзор", page)
        self.assertIn(f'value="{ContactMessage.Topic.PRESS}" selected', page)

    def test_panel_press_settings(self):
        admin = User.objects.create_superuser("admin", "a@example.com", "S3cure-pass!")
        self.client.force_login(admin)
        self.assertEqual(self.client.get("/ru/manage/press/").status_code, 200)
        response = self.client.post("/ru/manage/press/", {"enabled": "on", "press_email": "press@example.com",
                                                          "about": "Мы делаем программы."})
        self.assertEqual(response.status_code, 302)
        kit = PressKitSettings.load()
        self.assertFalse(kit.review_keys)
        page = self.client.get("/ru/press/").content.decode()
        self.assertIn("Мы делаем программы.", page)
        self.assertIn("press@example.com", page)
        self.assertNotIn("?topic=press", page)
