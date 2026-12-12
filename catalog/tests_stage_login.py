import shutil
import tempfile

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.utils import translation

from .models import Product, ProductBuild

MEDIA = tempfile.mkdtemp(prefix="tv-stage-")
MANIFEST = '{"version": "2.0", "files": [{"url": "https://www.techvault.tech/downloads/fm/fm-2.0-setup.exe"}]}'


@override_settings(MEDIA_ROOT=MEDIA, DEBUG=True)
class TestVersionsNeedLoginTests(TestCase):
    """Альфа- и бета-версии скачивают только зарегистрированные пользователи."""

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.addCleanup(translation.activate, "ru")
        self.product = Product.objects.create(kind="software", slug="fm", title="Frame Meter", price=0,
                                              is_published=True, release_stage="alpha")
        self.product.file.save("fm-1.0.zip", ContentFile(b"full"))
        self.user = User.objects.create_user("tester", "t@example.com", "S3cure-pass!")

    def _stage(self, stage):
        Product.objects.filter(pk=self.product.pk).update(release_stage=stage)

    def test_alpha_and_beta_redirect_anonymous_to_login(self):
        for stage in ("alpha", "beta"):
            self._stage(stage)
            response = self.client.get("/ru/catalog/fm/download/")
            self.assertEqual(response.status_code, 302, stage)
            self.assertIn("/accounts/login/?next=", response["Location"])
            self.assertIn("catalog/fm/", response["Location"])
        self.assertEqual(Product.objects.get(pk=self.product.pk).download_count, 0)

    def test_release_downloads_without_login(self):
        self._stage("release")
        response = self.client.get("/ru/catalog/fm/download/")
        self.assertEqual(response.status_code, 200)

    def test_logged_in_user_downloads_beta(self):
        self._stage("beta")
        self.client.force_login(self.user)
        self.assertEqual(self.client.get("/ru/catalog/fm/download/").status_code, 200)

    def test_demo_and_release_file_are_gated(self):
        ProductBuild.objects.create(product=self.product, edition="demo", os="any",
                                    file=ContentFile(b"demo", name="fm-demo.zip"))
        self.assertEqual(self.client.get("/ru/catalog/fm/demo/").status_code, 302)
        self.assertEqual(self.client.get("/downloads/fm/fm-1.0.zip").status_code, 302)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get("/ru/catalog/fm/demo/").status_code, 200)
        self.assertEqual(self.client.get("/downloads/fm/fm-1.0.zip").status_code, 200)

    def test_updater_still_gets_manifest_files(self):
        """Программа обновляется без входа — файлы из подписанного манифеста остаются публичными."""
        ProductBuild.objects.create(product=self.product, os="windows",
                                    file=ContentFile(b"setup", name="fm-2.0-setup.exe"))
        Product.objects.filter(pk=self.product.pk).update(update_manifest=MANIFEST)
        response = self.client.get("/downloads/fm/fm-2.0-setup.exe")
        self.assertEqual(response.status_code, 200)

    def test_product_page_shows_login_buttons(self):
        page = self.client.get("/ru/catalog/fm/").content.decode()
        self.assertIn("Войти и скачать", page)
        self.assertIn("/ru/accounts/signup/?next=/ru/catalog/fm/%23downloads", page)
        self.assertNotIn('href="/ru/catalog/fm/download/', page)
        self.client.force_login(self.user)
        page = self.client.get("/ru/catalog/fm/").content.decode()
        self.assertNotIn("Войти и скачать", page)
        self.assertIn("/ru/catalog/fm/download/", page)

    def test_signup_returns_to_product(self):
        response = self.client.post("/ru/accounts/signup/?next=/ru/catalog/fm/%23downloads", {
            "username": "newbie", "email": "n@example.com",
            "password1": "S3cure-pass!x", "password2": "S3cure-pass!x", "accept_terms": "on"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/ru/catalog/fm/#downloads")

    def test_signup_ignores_foreign_next(self):
        page = self.client.get("/ru/accounts/signup/?next=https://evil.example/").content.decode()
        self.assertNotIn('name="next" value="https://evil.example/"', page)
        response = self.client.post("/ru/accounts/signup/?next=https://evil.example/", {
            "username": "newbie2", "email": "n2@example.com",
            "password1": "S3cure-pass!x", "password2": "S3cure-pass!x", "accept_terms": "on"})
        self.assertEqual(response["Location"], "/ru/accounts/cabinet/")
