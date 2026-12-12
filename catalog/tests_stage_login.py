import shutil
import tempfile
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.utils import translation

from payments.models import Order

from .models import Product, ProductBuild

MEDIA = tempfile.mkdtemp(prefix="tv-stage-")
MANIFEST = '{"version": "2.0", "files": [{"url": "https://www.techvault.tech/downloads/fm/fm-2.0-setup.exe"}]}'


@override_settings(MEDIA_ROOT=MEDIA, DEBUG=True, PAYMENTS_PROVIDER="demo")
class TesterOnlyDownloadsTests(TestCase):
    """Альфа- и бета-версии скачивают только тестировщики, назначенные на продукт."""

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.addCleanup(translation.activate, "ru")
        self.product = Product.objects.create(kind="software", slug="fm", title="Frame Meter", price=0,
                                              is_published=True, release_stage="alpha")
        self.product.file.save("fm-1.0.zip", ContentFile(b"full"))
        self.user = User.objects.create_user("someone", "s@example.com", "S3cure-pass!")
        self.alpha = User.objects.create_user("alpha1", "a@example.com", "S3cure-pass!")
        self.beta = User.objects.create_user("beta1", "b@example.com", "S3cure-pass!")
        self.product.alpha_testers.add(self.alpha)
        self.product.beta_testers.add(self.beta)

    def _stage(self, stage):
        Product.objects.filter(pk=self.product.pk).update(release_stage=stage)

    def _get(self, user, url="/ru/catalog/fm/download/"):
        self.client.logout()
        if user:
            self.client.force_login(user)
        return self.client.get(url)

    def test_alpha_only_alpha_testers(self):
        self.assertEqual(self._get(self.alpha).status_code, 200)
        for user in (self.beta, self.user):
            response = self._get(user)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response["Location"], "/ru/catalog/fm/#downloads")
        response = self._get(None)
        self.assertIn("/accounts/login/?next=", response["Location"])

    def test_beta_alpha_and_beta_testers(self):
        self._stage("beta")
        self.assertEqual(self._get(self.alpha).status_code, 200)
        self.assertEqual(self._get(self.beta).status_code, 200)
        self.assertEqual(self._get(self.user).status_code, 302)

    def test_release_is_open_to_everyone(self):
        self._stage("release")
        self.assertEqual(self._get(None).status_code, 200)

    def test_admin_always_downloads(self):
        admin = User.objects.create_superuser("admin", "ad@example.com", "S3cure-pass!")
        self.assertEqual(self._get(admin).status_code, 200)

    def test_paid_alpha_tester_without_purchase_and_earlier_buyer(self):
        Product.objects.filter(pk=self.product.pk).update(price=Decimal("10"))
        self.assertEqual(self._get(self.alpha).status_code, 200)
        Order.objects.create(user=self.user, product=self.product, amount=Decimal("10"), status="paid")
        self.assertEqual(self._get(self.user).status_code, 200)
        # Новому покупателю купить нельзя, пока идёт закрытое тестирование
        stranger = User.objects.create_user("stranger", "x@example.com", "S3cure-pass!")
        self.client.force_login(stranger)
        page = self.client.get("/ru/catalog/fm/").content.decode()
        self.assertNotIn('data-open-dialog="pay-dialog"', page)
        self.assertIn("Хочу участвовать в тестировании", page)

    def test_demo_and_release_file_are_gated(self):
        ProductBuild.objects.create(product=self.product, edition="demo", os="any",
                                    file=ContentFile(b"demo", name="fm-demo.zip"))
        self.assertEqual(self._get(self.user, "/ru/catalog/fm/demo/").status_code, 302)
        self.assertEqual(self._get(self.user, "/downloads/fm/fm-1.0.zip").status_code, 302)
        self.assertEqual(self._get(self.alpha, "/ru/catalog/fm/demo/").status_code, 200)
        self.assertEqual(self._get(self.alpha, "/downloads/fm/fm-1.0.zip").status_code, 200)

    def test_updater_still_gets_manifest_files(self):
        """Программа обновляется без входа — файлы из подписанного манифеста остаются публичными."""
        ProductBuild.objects.create(product=self.product, os="windows",
                                    file=ContentFile(b"setup", name="fm-2.0-setup.exe"))
        Product.objects.filter(pk=self.product.pk).update(update_manifest=MANIFEST)
        self.assertEqual(self._get(None, "/downloads/fm/fm-2.0-setup.exe").status_code, 200)

    def test_product_page_states(self):
        page = self._get(None, "/ru/catalog/fm/").content.decode()
        self.assertIn("Я тестировщик — войти", page)
        self.assertNotIn('href="/ru/catalog/fm/download/', page)
        page = self._get(self.user, "/ru/catalog/fm/").content.decode()
        self.assertIn("/ru/contact/?topic=testing&amp;product=", page)
        self.assertIn("закрытое альфа-тестирование", page)
        page = self._get(self.alpha, "/ru/catalog/fm/").content.decode()
        self.assertIn("/ru/catalog/fm/download/", page)
        self.assertIn("Вы — альфа-тестировщик", page)

    def test_testing_request_prefills_contact(self):
        page = self._get(self.user, f"/ru/contact/?topic=testing&product={self.product.pk}").content.decode()
        self.assertIn("Хочу участвовать в тестировании", page)
        self.assertIn("someone", page)

    def test_cabinet_lists_tested_products(self):
        page = self._get(self.alpha, "/ru/accounts/cabinet/").content.decode()
        self.assertIn("На тестировании", page)
        self.assertIn("Frame Meter", page)
        page = self._get(self.beta, "/ru/accounts/cabinet/").content.decode()
        self.assertNotIn("На тестировании", page)  # сейчас альфа — бета-тестировщику пока нечего скачивать

    def test_unpublished_test_build_visible_to_assigned_tester(self):
        Product.objects.filter(pk=self.product.pk).update(is_published=False, for_testers=True)
        self.assertEqual(self._get(self.alpha, "/ru/catalog/fm/").status_code, 200)
        self.assertEqual(self._get(self.user, "/ru/catalog/fm/").status_code, 404)

    def test_panel_assigns_and_removes_testers(self):
        admin = User.objects.create_superuser("admin", "ad@example.com", "S3cure-pass!")
        self.client.force_login(admin)
        url = f"/ru/manage/products/{self.product.pk}/testers/"
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.post(url, {"action": "add", "stage": "alpha", "user": "S@EXAMPLE.COM"})
        self.assertTrue(self.product.alpha_testers.filter(pk=self.user.pk).exists())
        # Перевод в бету убирает из альфы
        self.client.post(url, {"action": "add", "stage": "beta", "user": "someone"})
        self.assertFalse(self.product.alpha_testers.filter(pk=self.user.pk).exists())
        self.assertTrue(self.product.beta_testers.filter(pk=self.user.pk).exists())
        self.client.post(url, {"action": "remove", "stage": "beta", "user": self.user.pk})
        self.assertFalse(self.product.beta_testers.filter(pk=self.user.pk).exists())
        page = self.client.post(url, {"action": "add", "stage": "alpha", "user": "nobody"}).content.decode()
        self.assertIn("не найден", page)

    def test_signup_returns_to_product(self):
        response = self.client.post("/ru/accounts/signup/?next=/ru/catalog/fm/%23downloads", {
            "username": "newbie", "email": "n@example.com",
            "password1": "S3cure-pass!x", "password2": "S3cure-pass!x", "accept_terms": "on"})
        self.assertEqual(response["Location"], "/ru/catalog/fm/#downloads")

    def test_signup_ignores_foreign_next(self):
        response = self.client.post("/ru/accounts/signup/?next=https://evil.example/", {
            "username": "newbie2", "email": "n2@example.com",
            "password1": "S3cure-pass!x", "password2": "S3cure-pass!x", "accept_terms": "on"})
        self.assertEqual(response["Location"], "/ru/accounts/cabinet/")


@override_settings(MEDIA_ROOT=MEDIA, DEBUG=True)
class PromoShotsTests(TestCase):
    def setUp(self):
        self.addCleanup(translation.activate, "ru")
        self.product = Product.objects.create(kind="software", slug="df", title="DiskForge", price=Decimal("65"),
                                              is_published=True, features="Клонирование дисков\nБэкап по расписанию")
        self.admin = User.objects.create_superuser("admin", "ad@example.com", "S3cure-pass!")
        self.url = f"/ru/manage/products/{self.product.pk}/promo/"

    def test_page_for_admin_only(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.force_login(self.admin)
        page = self.client.get(self.url).content.decode()
        self.assertIn("promo-shots.js", page)
        import json

        self.assertIn(json.dumps("Клонирование дисков")[1:-1], page)  # преимущества — в значениях по умолчанию

    def test_save_to_gallery(self):
        import io

        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (1200, 630), "#0b4f8a").save(buf, "PNG")
        self.client.force_login(self.admin)
        response = self.client.post(self.url, {"image": ContentFile(buf.getvalue(), name="promo.png"),
                                               "caption": "Клон за минуту"})
        self.assertTrue(response.json()["ok"])
        shot = self.product.images.get()
        self.assertEqual(shot.caption, "Клон за минуту")
        self.assertEqual((shot.width, shot.height), (1200, 630))
        bad = self.client.post(self.url, {"image": ContentFile(b"not an image", name="x.png")})
        self.assertEqual(bad.status_code, 400)
