import json
import shutil
import tempfile
from decimal import Decimal
from pathlib import Path

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts import roles
from payments.models import Order

from .models import Product, ProductBuild

MEDIA = tempfile.mkdtemp(prefix="tv-builds-")
WIN_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
MAC_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 Safari/605.1.15"
LINUX_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
PHONE_UA = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"


@override_settings(MEDIA_ROOT=MEDIA, UPLOAD_CHUNK_SIZE=4, DOWNLOADS_ACCEL_PREFIX="", PAYMENTS_CURRENCY="USD")
class ProductBuildTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_user("boss", password="S3cure-pass!")
        roles.set_role(self.admin, roles.ADMINS)
        self.buyer = User.objects.create_user("buyer", password="S3cure-pass!")
        self.product = Product.objects.create(kind="software", slug="tool", title="Tool", short_description="s",
                                              description="d", platform="cross", price=Decimal("10"))

    def _build(self, os_name, content):
        b = ProductBuild(product=self.product, os=os_name)
        b.file.save(f"tool-{os_name}.bin", ContentFile(content))
        return b

    def _form(self, **extra):
        data = {"kind": "software", "title": "Tool", "slug": "tool", "genre": "", "short_description": "s",
                "description": "d", "developer": "", "version": "1.0", "release_stage": "release",
                "platform": "cross", "price": "10", "changelog": "", "system_requirements": "",
                "is_published": "on"}
        data.update(extra)
        self.client.force_login(self.admin)
        return self.client.post(reverse("dashboard:product_edit", args=[self.product.pk]), data)

    def _chunked(self, payload, filename):
        self.client.force_login(self.admin)
        r = self.client.post(reverse("dashboard:upload_create"), json.dumps({"filename": filename, "size": len(payload)}),
                             content_type="application/json")
        upload_id = r.json()["id"]
        for offset in range(0, len(payload), 4):
            self.client.post(reverse("dashboard:upload_chunk", args=[upload_id]), payload[offset:offset + 4],
                             content_type="application/octet-stream", HTTP_X_UPLOAD_OFFSET=str(offset))
        return upload_id

    def _content(self, resp):
        data = b"".join(resp.streaming_content)
        resp.close()
        return data

    def test_form_shows_os_fields(self):
        self.client.force_login(self.admin)
        page = self.client.get(reverse("dashboard:product_edit", args=[self.product.pk]))
        for os_name in ("windows", "linux", "macos"):
            self.assertContains(page, f'name="build_{os_name}"')
            self.assertContains(page, f'data-upload-for="build_{os_name}"')

    def test_chunked_and_plain_uploads_and_clear(self):
        win = self._chunked(b"WIN-BUILD!", "Tool-Setup.exe")
        resp = self._form(build_windows_upload=win,
                          build_linux=SimpleUploadedFile("tool.AppImage", b"LINUX"))
        self.assertRedirects(resp, reverse("dashboard:products"))
        builds = {b.os: b for b in self.product.builds.all()}
        self.assertEqual(set(builds), {"windows", "linux"})
        self.assertEqual(builds["windows"].file.name, "downloads/Tool-Setup.exe")
        self.assertEqual(Path(MEDIA, "downloads", "Tool-Setup.exe").read_bytes(), b"WIN-BUILD!")

        # «Очистить» удаляет сборку и файл
        linux_path = Path(MEDIA, builds["linux"].file.name)
        self._form(**{"build_linux-clear": "on"})
        self.assertEqual(list(self.product.builds.values_list("os", flat=True)), ["windows"])
        self.assertFalse(linux_path.exists())

    def test_download_per_os_requires_purchase(self):
        self._build("windows", b"W")
        self._build("macos", b"M")
        url = reverse("catalog:download_os", args=["tool", "macos"])
        self.client.force_login(self.buyer)
        self.assertRedirects(self.client.get(url), self.product.get_absolute_url())
        Order.objects.create(user=self.buyer, product=self.product, amount=10, currency="USD",
                             provider="demo", status="paid")
        self.assertEqual(self._content(self.client.get(url)), b"M")
        self.assertEqual(self.client.get(reverse("catalog:download_os", args=["tool", "linux"])).status_code, 404)
        self.assertEqual(self.client.get(reverse("catalog:download_os", args=["tool", "dos"])).status_code, 404)

    def test_generic_download_picks_visitor_os(self):
        self._build("windows", b"W")
        self._build("macos", b"M")
        self.product.price = 0
        self.product.save()
        url = reverse("catalog:download", args=["tool"])
        self.assertEqual(self._content(self.client.get(url, HTTP_USER_AGENT=WIN_UA)), b"W")
        self.assertEqual(self._content(self.client.get(url, HTTP_USER_AGENT=MAC_UA)), b"M")
        # Для Linux сборки нет, для телефона ОС не определить — выбор на странице продукта
        self.assertRedirects(self.client.get(url, HTTP_USER_AGENT=LINUX_UA),
                             self.product.get_absolute_url() + "#downloads", fetch_redirect_response=False)
        self.assertRedirects(self.client.get(url, HTTP_USER_AGENT=PHONE_UA),
                             self.product.get_absolute_url() + "#downloads", fetch_redirect_response=False)

    def test_product_page_lists_os_buttons(self):
        self._build("windows", b"W")
        self._build("linux", b"L")
        self.product.price = 0
        self.product.save()
        page = self.client.get(self.product.get_absolute_url(), HTTP_USER_AGENT=LINUX_UA)
        self.assertContains(page, reverse("catalog:download_os", args=["tool", "windows"]))
        self.assertContains(page, reverse("catalog:download_os", args=["tool", "linux"]))
        self.assertNotContains(page, reverse("catalog:download_os", args=["tool", "macos"]))
        # Главная кнопка — под систему посетителя, остальные ОС — в списке «Другие версии»
        html = page.content.decode()
        linux_url = reverse("catalog:download_os", args=["tool", "linux"])
        windows_url = reverse("catalog:download_os", args=["tool", "windows"])
        self.assertIn(f'class="btn btn-lg" href="{linux_url}"', html)
        self.assertLess(html.index("more-downloads"), html.index(f'href="{windows_url}"'))
        self.assertNotContains(page, "Скоро будет доступно")

    def test_deleting_build_keeps_shared_file(self):
        b = self._build("windows", b"W")
        self.product.file.name = b.file.name
        self.product.save()
        b.delete()
        self.assertTrue(Path(MEDIA, self.product.file.name).exists())
