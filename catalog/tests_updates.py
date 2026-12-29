import json
import shutil
import tempfile
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from accounts import roles
from payments.models import Order

from .models import Product, ProductBuild

MEDIA = tempfile.mkdtemp(prefix="tv-upd-")
# Подписанный манифест: CRLF, юникод и порядок ключей должны сохраниться байт в байт
MANIFEST = ('{\r\n  "product": "diskforge-commercial",\r\n  "version": "2.2.0",\r\n  "notes": "Исправления",\r\n'
            '  "files": {"windows": "https://www.techvault.tech/downloads/g/G-2.2.0-setup-x64-full.exe",\r\n'
            '            "linux": "https://www.techvault.tech/downloads/g/G-2.2.0-linux-amd64-full.tar"},\r\n'
            '  "signature": "AbC+/="\r\n}\r\n')


@override_settings(MEDIA_ROOT=MEDIA, DOWNLOADS_ACCEL_PREFIX="", PAYMENTS_PROVIDER="demo", PAYMENTS_CURRENCY="USD")
class OnlineUpdatesTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        cache.clear()
        self.addCleanup(translation.activate, "ru")
        self.admin = User.objects.create_user("boss", password="S3cure-pass!")
        roles.set_role(self.admin, roles.ADMINS)
        self.buyer = User.objects.create_user("buyer", password="S3cure-pass!")
        self.product = Product.objects.create(kind="software", slug="g", title="G", short_description="s",
                                              description="d", price=Decimal("20"), platform="cross",
                                              is_published=True)
        self.win = ProductBuild(product=self.product, os="windows")
        self.win.file.save("G-2.2.0-setup-x64-full.exe", ContentFile(b"WIN"))

    def _content(self, resp):
        self.assertEqual(resp.status_code, 200)
        data = b"".join(resp.streaming_content)
        resp.close()
        return data

    # --- Манифест ---

    def test_manifest_served_verbatim_without_redirects(self):
        self.product.update_manifest = MANIFEST
        self.product.save()
        url = "/downloads/g/updates.json"
        self.assertEqual(reverse("update_manifest", args=["g"]), url)
        for host in ("techvault.tech", "www.techvault.tech"):
            r = self.client.get(url, HTTP_HOST=host, secure=True)
            self.assertEqual(r.status_code, 200, host)
            self.assertEqual(r.content, MANIFEST.encode("utf-8"))
            self.assertEqual(r["Content-Type"], "application/json; charset=utf-8")
            self.assertEqual(r["Cache-Control"], "no-cache")
        self.assertEqual(self.client.head(url).status_code, 200)

    def test_separate_update_name(self):
        """Программа проверяет /downloads/diskforge-commercial/, а адрес продукта на сайте — другой."""
        self.product.update_manifest = MANIFEST
        self.product.update_slug = "g-commercial"
        self.product.distribution = Product.Distribution.SHAREWARE
        self.product.save()
        self.assertEqual(self.client.get("/downloads/g-commercial/updates.json").content, MANIFEST.encode())
        self.assertEqual(self._content(self.client.get("/downloads/g-commercial/G-2.2.0-setup-x64-full.exe")), b"WIN")
        self.assertEqual(self.client.get("/downloads/g/updates.json").status_code, 200)  # и по адресу продукта
        other = Product.objects.create(slug="other", title="O", short_description="s", description="d")
        self.client.force_login(self.admin)
        translation.activate("ru")  # запросы программы — без языка, то есть на английском
        r = self.client.post(reverse("dashboard:product_edit", args=[other.pk]), {
            "kind": "game", "title": "O", "slug": "other", "genre": "", "short_description": "s",
            "description": "d", "developer": "", "version": "1.0", "release_stage": "release",
            "platform": "windows", "price": "0", "changelog": "", "system_requirements": "",
            "update_slug": "g-commercial"})
        self.assertContains(r, "Это имя уже занято")

    def test_no_manifest_or_hidden_product_is_404(self):
        self.assertEqual(self.client.get("/downloads/g/updates.json").status_code, 404)
        self.product.update_manifest = MANIFEST
        self.product.is_published = False
        self.product.save()
        self.assertEqual(self.client.get("/downloads/g/updates.json").status_code, 404)

    # --- Файлы релиза по имени ---

    def test_release_file_follows_purchase_rules(self):
        url = "/downloads/g/G-2.2.0-setup-x64-full.exe"
        r = self.client.get(url)
        self.assertEqual(r.status_code, 302)  # платный: без покупки — на страницу продукта
        self.client.force_login(self.buyer)
        Order.objects.create(user=self.buyer, product=self.product, amount=20, currency="USD", provider="demo",
                             status="paid")
        self.assertEqual(self._content(self.client.get(url)), b"WIN")
        self.assertEqual(self.client.get("/downloads/g/other.exe").status_code, 404)
        self.assertEqual(self.client.get("/downloads/g/..%2Fsecret.exe").status_code, 404)

    def test_manifest_files_public_without_login_cookies_or_redirects(self):
        """Программа скачивает обновление по ссылке из манифеста: 200, байты файла, без cookie."""
        url = "/downloads/g/G-2.2.0-setup-x64-full.exe"
        self.product.update_manifest = MANIFEST
        self.product.save()
        r = self.client.get(url)
        self.assertEqual(r["Content-Length"], "3")
        self.assertNotIn("html", r["Content-Type"])
        self.assertEqual(self._content(r), b"WIN")
        self.assertFalse(r.cookies)
        self.assertEqual(self.client.head(url).status_code, 200)
        # Файл, которого нет в манифесте, по-прежнему только после покупки
        other = ProductBuild(product=self.product, os="macos")
        other.file.save("G-2.2.0-macos.dmg", ContentFile(b"MAC"))
        self.assertEqual(self.client.get("/downloads/g/G-2.2.0-macos.dmg").status_code, 302)
        # Снятый с публикации продукт — 404, даже если манифест остался
        self.product.is_published = False
        self.product.save()
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_manifest_under_separate_update_name(self):
        self.product.update_slug = "g-commercial"
        self.product.update_manifest = MANIFEST.replace("/downloads/g/", "/downloads/g-commercial/")
        self.product.save()
        self.assertEqual(self._content(self.client.get("/downloads/g-commercial/G-2.2.0-setup-x64-full.exe")), b"WIN")

    def test_shareware_and_demo_are_public(self):
        self.product.distribution = Product.Distribution.SHAREWARE
        self.product.save()
        self.assertEqual(self._content(self.client.get("/downloads/g/G-2.2.0-setup-x64-full.exe")), b"WIN")
        demo = ProductBuild(product=self.product, os="any", edition="demo")
        demo.file.save("G-demo.zip", ContentFile(b"DEMO"))
        self.product.distribution = Product.Distribution.STANDARD
        self.product.save()
        self.assertEqual(self._content(self.client.get("/downloads/g/G-demo.zip")), b"DEMO")

    def test_name_with_django_suffix_still_matches(self):
        self.win.file.save("G-2.2.0-setup-x64-full.exe", ContentFile(b"WIN2"))  # имя занято — будет суффикс
        self.assertNotEqual(self.win.file.name.rsplit("/", 1)[-1], "G-2.2.0-setup-x64-full.exe")
        self.client.force_login(self.admin)  # администратору платное доступно
        self.assertEqual(self._content(self.client.get("/downloads/g/G-2.2.0-setup-x64-full.exe")), b"WIN2")

    # --- Панель ---

    def _form(self, **extra):
        data = {"kind": "software", "title": "G", "slug": "g", "genre": "", "short_description": "s",
                "description": "d", "developer": "", "version": "2.2.0", "release_stage": "release",
                "platform": "cross", "price": "20", "distribution": "standard", "trial_days": "",
                "demo_note": "", "changelog": "", "system_requirements": "", "is_published": "on"}
        data.update(extra)
        return self.client.post(reverse("dashboard:product_edit", args=[self.product.pk]), data, follow=True)

    def test_dashboard_upload_manifest(self):
        self.client.force_login(self.admin)
        page = self.client.get(reverse("dashboard:product_edit", args=[self.product.pk]))
        self.assertContains(page, 'name="update_manifest_file"')
        self.assertContains(page, "/downloads/g/updates.json")

        r = self._form(update_manifest_file=SimpleUploadedFile("updates.json", b"<html>login</html>"))
        self.assertContains(r, "Это не JSON-файл")
        self.product.refresh_from_db()
        self.assertEqual(self.product.update_manifest, "")

        r = self._form(update_manifest_file=SimpleUploadedFile("updates.json", MANIFEST.encode("utf-8")))
        # Файла для Linux ещё нет — предупреждение
        self.assertContains(r, "G-2.2.0-linux-amd64-full.tar")
        self.product.refresh_from_db()
        self.assertEqual(self.product.update_manifest, MANIFEST)
        self.assertEqual(self.product.update_manifest_version, "2.2.0")
        self.assertEqual(self.client.get("/downloads/g/updates.json").content, MANIFEST.encode("utf-8"))

        # Обычное сохранение формы манифест не трогает
        self._form()
        self.product.refresh_from_db()
        self.assertEqual(self.product.update_manifest, MANIFEST)
        page = self.client.get(reverse("dashboard:product_edit", args=[self.product.pk]))
        self.assertContains(page, "2.2.0")

        self._form(update_manifest_clear="on")
        self.product.refresh_from_db()
        self.assertEqual(self.product.update_manifest, "")
        self.assertEqual(self.client.get("/downloads/g/updates.json").status_code, 404)

    def test_signed_payload_manifest_sets_update_name(self):
        """Подписанный манифест: данные в base64 в payload, ссылки — на другое имя (как у DiskForge)."""
        import base64

        payload = {"version": "2.2.0", "platforms": {
            "windows-x64": {"url": "https://www.techvault.tech/downloads/g-commercial/G-2.2.0-setup-x64-full.exe"},
            "linux-amd64": {"url": "https://www.techvault.tech/downloads/g-commercial/G-2.2.0-linux-amd64-full.tar"}}}
        manifest = json.dumps({"schema": 1, "payload": base64.b64encode(json.dumps(payload).encode()).decode(),
                               "signature": "sig=="}, indent=2)
        self.client.force_login(self.admin)
        r = self._form(update_manifest_file=SimpleUploadedFile("updates.json", manifest.encode()))
        self.assertContains(r, "/downloads/g-commercial/")
        self.assertContains(r, "G-2.2.0-linux-amd64-full.tar")  # файла для Linux нет
        self.assertNotContains(r, "G-2.2.0-setup-x64-full.exe</")
        self.product.refresh_from_db()
        self.assertEqual(self.product.update_slug, "g-commercial")
        self.assertEqual(self.product.update_manifest_version, "2.2.0")
        self.assertEqual(self.client.get("/downloads/g-commercial/updates.json").content, manifest.encode())

    def test_manifest_must_be_object(self):
        self.client.force_login(self.admin)
        r = self._form(update_manifest_file=SimpleUploadedFile("updates.json", json.dumps([1]).encode()))
        self.assertContains(r, "JSON-объект")
