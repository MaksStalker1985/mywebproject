"""Лендинг Marine AMS: импорт из материалов проекта и продукт с ценой по запросу."""
import shutil
import tempfile
from io import StringIO

from django.core.management import call_command
from django.test import TestCase, override_settings

from catalog.content.marine_ams import texts as T
from catalog.models import Product

MEDIA = tempfile.mkdtemp(prefix="tv-ams-")


@override_settings(MEDIA_ROOT=MEDIA)
class MarineAmsImportTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def _import(self, *args):
        out = StringIO()
        call_command("import_marine_ams", *args, stdout=out)
        return Product.objects.get(slug="marine-ams"), out.getvalue()

    def test_import_creates_draft_landing_with_screenshots(self):
        product, _out = self._import()
        self.assertFalse(product.is_published)
        self.assertTrue(product.price_on_request)
        self.assertFalse(product.is_free)
        self.assertEqual(product.images.count(), len(T.SCREENSHOTS))
        self.assertTrue(product.cover)
        for lang in ("", "_en", "_uk"):
            self.assertTrue(getattr(product, f"highlights{lang}") and getattr(product, f"faq{lang}"))
        self.assertEqual(len(product.highlight_items), 9)
        # Повторный запуск: без дублей и без перезаписи правок из Панели
        Product.objects.filter(pk=product.pk).update(short_description="Своё описание")
        product, out = self._import("--publish")
        self.assertEqual(product.images.count(), len(T.SCREENSHOTS))
        self.assertEqual(product.short_description, "Своё описание")
        self.assertTrue(product.is_published)
        self.assertIn("скриншоты уже есть", out)

    def test_quote_only_page(self):
        self._import("--publish")
        page = self.client.get("/ru/catalog/marine-ams/").content.decode()
        self.assertIn("Цена по запросу", page)
        self.assertIn("Запросить предложение", page)
        self.assertIn("topic=corporate", page)
        self.assertNotIn("Бесплатно", page)
        self.assertNotIn("Скоро будет доступно", page)
        self.assertNotIn('data-open-dialog="pay-dialog"', page)
        self.assertNotIn('"offers"', page)
        self.assertIn("Резервированные станции", page)
        en = self.client.get("/en/catalog/marine-ams/").content.decode()
        self.assertIn("Redundant workstations", en)
        self.assertIn("Price on request", en)
        catalog = self.client.get("/ru/catalog/software/").content.decode()
        self.assertIn("Цена по запросу", catalog)
        self.assertIn("price on request", self.client.get("/llms.txt").content.decode())

    def test_download_requires_purchase(self):
        product, _ = self._import("--publish")
        product.file.name = "downloads/ams.bin"
        product.save()
        from django.urls import reverse

        resp = self.client.get(reverse("catalog:download", args=[product.slug]))
        self.assertEqual(resp.status_code, 302)  # не бесплатно — скачать без покупки нельзя
