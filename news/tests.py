from datetime import timedelta

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone, translation

from accounts import roles
from catalog.models import Product

from .models import News, Subscriber


class NewsTests(TestCase):
    def setUp(self):
        self.addCleanup(translation.activate, "ru")

    def test_list_detail_and_home(self):
        News.objects.create(slug="v22", tag="update", title_ru="Вышла 2.2", title_en="Version 2.2 is out",
                            excerpt_ru="Коротко", body_ru="Текст")
        News.objects.create(slug="future", title_ru="Будущее", published_at=timezone.now() + timedelta(days=1))
        News.objects.create(slug="draft", title_ru="Черновик", is_published=False)
        page = self.client.get("/ru/news/")
        self.assertContains(page, "Вышла 2.2")
        self.assertNotContains(page, "Будущее")
        self.assertNotContains(page, "Черновик")
        self.assertContains(self.client.get("/en/news/v22/"), "Version 2.2 is out")
        self.assertEqual(self.client.get("/ru/news/draft/").status_code, 404)
        self.assertContains(self.client.get("/ru/"), "Вышла 2.2")
        self.assertContains(self.client.get("/ru/news/?tag=update"), "Вышла 2.2")
        self.assertNotContains(self.client.get("/ru/news/?tag=devlog"), "Вышла 2.2")

    def test_dashboard_crud(self):
        admin = User.objects.create_user("boss", password="S3cure-pass!")
        roles.set_role(admin, roles.ADMINS)
        self.client.force_login(admin)
        self.assertEqual(self.client.get(reverse("dashboard:news")).status_code, 200)
        resp = self.client.post(reverse("dashboard:news_create"), {
            "title_ru": "Новый релиз", "tag": "update", "published_at": "2026-12-01T10:00", "is_published": "on"})
        self.assertRedirects(resp, reverse("dashboard:news"))
        item = News.objects.get()
        self.assertTrue(item.slug)
        self.client.post(reverse("dashboard:news_delete", args=[item.pk]))
        self.assertFalse(News.objects.exists())

    def test_dashboard_only_staff(self):
        user = User.objects.create_user("u", password="S3cure-pass!")
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse("dashboard:news")).status_code, 403)
        self.assertEqual(self.client.get(reverse("dashboard:subscribers")).status_code, 403)


class SubscribeTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(translation.activate, "ru")

    def test_double_opt_in_and_unsubscribe(self):
        resp = self.client.post("/en/news/subscribe/", {"email": "Fan@Example.com", "next": "/en/"})
        self.assertRedirects(resp, "/en/")
        sub = Subscriber.objects.get()
        self.assertEqual(sub.email, "fan@example.com")
        self.assertEqual(sub.language, "en")
        self.assertFalse(sub.confirmed)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(sub.token, mail.outbox[0].body)
        self.client.get(reverse("news:confirm", args=[sub.token]))
        sub.refresh_from_db()
        self.assertTrue(sub.confirmed)
        # Повторная подписка подтверждённого адреса — письмо не шлём, запись одна
        self.client.post("/ru/news/subscribe/", {"email": "fan@example.com"})
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(Subscriber.objects.count(), 1)
        # GET отписки ничего не удаляет (сканеры ссылок), POST удаляет
        url = reverse("news:unsubscribe", args=[sub.token])
        self.assertContains(self.client.get(url), "fan@example.com")
        self.assertTrue(Subscriber.objects.exists())
        self.client.post(url)
        self.assertFalse(Subscriber.objects.exists())

    def test_rejects_bad_email_and_foreign_next(self):
        resp = self.client.post("/ru/news/subscribe/", {"email": "nope", "next": "https://evil.example/"})
        self.assertRedirects(resp, "/ru/", fetch_redirect_response=False)
        self.assertFalse(Subscriber.objects.exists())

    def test_rate_limit(self):
        for i in range(12):
            self.client.post("/ru/news/subscribe/", {"email": f"a{i}@example.com"})
        self.assertEqual(Subscriber.objects.count(), 10)

    def test_csv_export(self):
        admin = User.objects.create_user("boss", password="S3cure-pass!")
        roles.set_role(admin, roles.ADMINS)
        Subscriber.objects.create(email="ok@example.com", confirmed=True, confirmed_at=timezone.now())
        Subscriber.objects.create(email="wait@example.com")
        self.client.force_login(admin)
        csv = self.client.get(reverse("dashboard:subscribers") + "?export=csv").content.decode()
        self.assertIn("ok@example.com", csv)
        self.assertNotIn("wait@example.com", csv)


class ShowcaseTests(TestCase):
    def setUp(self):
        self.addCleanup(translation.activate, "ru")

    def test_product_card_on_home(self):
        Product.objects.create(title="DiskForge", slug="diskforge", kind="software", price=25, is_published=True,
                               features="Резервные копии\n- Клонирование дисков", badge_en="Professional Software")
        page = self.client.get("/ru/")
        self.assertContains(page, "showcase-card")
        self.assertContains(page, "Клонирование дисков")
        self.assertContains(self.client.get("/en/"), "Professional Software")


class LiveProductsTests(TestCase):
    """Главная с продуктами, которые есть на techvault.tech: DiskForge и MarineWorld."""

    def setUp(self):
        self.addCleanup(translation.activate, "ru")

    def test_migration_fills_only_empty_fields(self):
        from importlib import import_module

        from django.apps import apps

        fill = import_module("catalog.migrations.0015_fill_showcase_texts").fill
        disk = Product.objects.create(title="DiskForge", slug="diskforge", kind="software", price=65, is_published=True)
        game = Product.objects.create(title="MarineWorld", slug="marineworld", kind="game", is_published=True,
                                      badge="Моя метка")
        fill(apps, None)
        disk.refresh_from_db()
        game.refresh_from_db()
        self.assertIn("Disk to Disk", disk.features)
        self.assertEqual(disk.badge_en, "Professional Software")
        self.assertEqual(game.badge, "Моя метка")  # заполненное в Панели не трогаем
        self.assertIn("in-game constructor", game.features_en)

    def test_home_without_news_shows_product_releases_software_first(self):
        Product.objects.create(title="MarineWorld", slug="marineworld", kind="game", is_published=True,
                               version="0.0.11a")
        Product.objects.create(title="DiskForge", slug="diskforge", kind="software", price=65, is_published=True,
                               version="2.2.1", platform="cross")
        html = self.client.get("/ru/").content.decode()
        self.assertIn("DiskForge 2.2.1", html)
        self.assertIn("MarineWorld 0.0.11a", html)
        self.assertLess(html.index('href="/ru/catalog/diskforge/"'), html.index('href="/ru/catalog/marineworld/"'))
        self.assertIn("Linux", html)
        self.assertNotIn("macOS", html)
