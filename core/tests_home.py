import shutil
import tempfile
from io import BytesIO

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import translation
from PIL import Image

from accounts import roles

from .models import HomeSettings

MEDIA = tempfile.mkdtemp(prefix="tv-home-")


def _png():
    buf = BytesIO()
    Image.new("RGBA", (20, 20), (0, 128, 255, 255)).save(buf, "PNG")
    return SimpleUploadedFile("hero.png", buf.getvalue(), content_type="image/png")


@override_settings(MEDIA_ROOT=MEDIA)
class HomeSettingsTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.addCleanup(translation.activate, "ru")
        self.admin = User.objects.create_user("boss", password="S3cure-pass!")
        roles.set_role(self.admin, roles.ADMINS)
        self.url = reverse("dashboard:home_settings")

    def _data(self, **extra):
        data = {"show_stats": "on", "show_featured": "on", "show_latest": "on", "show_forum": "on"}
        data.update(extra)
        return data

    def test_defaults_without_settings(self):
        page = self.client.get("/ru/")
        self.assertContains(page, "<h1>Программное обеспечение и игры от производителя</h1>")
        self.assertContains(page, "игры от TechVault.tech.<br>Разрабатываем ПО по заказу.")
        self.assertContains(page, "Напрямую от разработчика")
        self.assertContains(page, "Будьте в курсе")
        self.assertFalse(HomeSettings.objects.exists())

    def test_only_admin(self):
        user = User.objects.create_user("u", password="S3cure-pass!")
        self.client.force_login(user)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_admin_edits_texts_per_language(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        resp = self.client.post(self.url, self._data(
            title_ru="Новый заголовок", title_en="New headline", lead_ru="Строка 1\nСтрока 2",
            button1_ru="В каталог", button1_url="/ru/catalog/", announcement_ru="Скидка 20%",
            announcement_url="https://techvault.tech/ru/catalog/", featured_title_ru="Хиты", show_forum=""))
        self.assertRedirects(resp, self.url)
        ru = self.client.get("/ru/")
        self.assertContains(ru, "Новый заголовок")
        self.assertContains(ru, "Строка 1<br>Строка 2")
        self.assertContains(ru, "В каталог")
        self.assertContains(ru, 'href="/ru/catalog/"')
        self.assertContains(ru, "Скидка 20%")
        self.assertNotContains(ru, "quick-links")
        en = self.client.get("/en/")
        self.assertContains(en, "New headline")
        self.assertContains(en, "Скидка 20%")  # нет английского варианта — русский
        # Украинского варианта нет — показывается русский
        self.assertContains(self.client.get("/uk/"), "Новый заголовок")

    def test_rejects_unsafe_links(self):
        self.client.force_login(self.admin)
        resp = self.client.post(self.url, self._data(button1_url="javascript:alert(1)"))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(HomeSettings.objects.exists())

    def test_hero_image_upload_and_replace(self):
        self.client.force_login(self.admin)
        self.client.post(self.url, self._data(hero_image=_png()))
        first = HomeSettings.load().hero_image.name
        self.assertTrue(first.startswith("covers/home/"))
        self.assertContains(self.client.get("/ru/"), "home-hero has-image")
        self.client.post(self.url, self._data(hero_image=_png()))
        second = HomeSettings.load().hero_image.name
        self.assertNotEqual(first, second)
        storage = HomeSettings.load().hero_image.storage
        self.assertFalse(storage.exists(first))
        self.assertTrue(storage.exists(second))
