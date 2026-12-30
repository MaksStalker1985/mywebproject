import json
import re
import shutil
import tempfile
from decimal import Decimal

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from accounts import roles
from payments.models import Order

from .models import LicenseTerm, LicenseUpdatePolicy, Product, ProductBuild

MEDIA = tempfile.mkdtemp(prefix="tv-sales-")
WIN_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
MAC_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 Safari/605.1.15"


@override_settings(MEDIA_ROOT=MEDIA, DOWNLOADS_ACCEL_PREFIX="", PAYMENTS_PROVIDER="demo", PAYMENTS_CURRENCY="EUR")
class ProductPageSalesTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        cache.clear()
        self.addCleanup(translation.activate, "ru")
        self.product = Product.objects.create(
            kind="software", slug="df", title="DiskForge", short_description="Резервные копии дисков",
            short_description_en="Disk backups", description="Описание RU", description_en="Description EN",
            price=Decimal("25"), platform="cross", distribution="shareware", trial_days=30, is_published=True,
            license_term=LicenseTerm.objects.get(period=""), license_devices=2,
            license_updates=LicenseUpdatePolicy.objects.get(name_en="Free updates within the current version"),
            license_note="Поддержка по e-mail\n- Без подписки", license_note_en="E-mail support")
        for os_name, data in (("windows", b"W"), ("linux", b"L")):
            b = ProductBuild(product=self.product, os=os_name)
            b.file.save(f"df-{os_name}.bin", ContentFile(data))
        demo = ProductBuild(product=self.product, os="windows", edition="demo")
        demo.file.save("df-demo.bin", ContentFile(b"D"))
        self.url = self.product.get_absolute_url()

    def _buttons(self, page):
        hero = page.content.decode().split('id="downloads"', 1)[1].split("</div>", 1)[0]
        return re.findall(r'<a class="btn btn-lg[^"]*" href="([^"]+)"', hero)

    def test_one_main_download_for_visitor_os(self):
        page = self.client.get(self.url, HTTP_USER_AGENT=WIN_UA)
        win = reverse("catalog:download_os", args=["df", "windows"])
        self.assertEqual(self._buttons(page)[0], win)
        self.assertNotIn(reverse("catalog:download_os", args=["df", "linux"]), self._buttons(page))
        self.assertContains(page, "Скачать актуальную версию")
        self.assertContains(page, "Другие версии и платформы")
        self.assertContains(page, reverse("catalog:demo_os", args=["df", "windows"]))  # демо — в списке
        # Система без своей сборки — показываем все ОС кнопками
        page = self.client.get(self.url, HTTP_USER_AGENT=MAC_UA)
        self.assertEqual(len([u for u in self._buttons(page) if "/download/" in u]), 2)

    def test_license_box(self):
        page = self.client.get(self.url)
        self.assertContains(page, "Что входит в лицензию")
        for text in ("бессрочная", "Компьютеров на одну лицензию: 2", "в пределах текущей версии",
                     "Поддержка по e-mail", "Без подписки", "пробный период 30"):
            self.assertContains(page, text)
        buyer = User.objects.create_user("b", "b@example.com", "S3cure-pass!")
        Order.objects.create(user=buyer, product=self.product, amount=25, currency="EUR", provider="demo",
                             status="paid")
        self.client.force_login(buyer)
        self.assertNotContains(self.client.get(self.url), "Что входит в лицензию")

    def test_texts_per_language_with_fallback(self):
        page = self.client.get("/en/catalog/df/")
        self.assertContains(page, "Disk backups")
        self.assertContains(page, "Description EN")
        self.assertContains(page, "E-mail support")
        page = self.client.get("/uk/catalog/df/")  # украинского нет — русский текст
        self.assertContains(page, "Резервные копии дисков")

    def test_structured_data_and_previews(self):
        self.product.cover.save("cover.png", ContentFile(b"png"))
        self.product.short_description = 'Копии </script><b>"дисков"</b>'
        self.product.save()
        page = self.client.get(self.url).content.decode()
        raw = page.split('<script type="application/ld+json">', 1)[1].split("</script>", 1)[0]
        data = json.loads(raw)[0]  # затем FAQPage (если есть) и BreadcrumbList
        self.assertEqual((data["@type"], data["name"], data["offers"]["price"], data["offers"]["priceCurrency"]),
                         ("SoftwareApplication", "DiskForge", "25.00", "EUR"))
        self.assertIn("Windows", data["operatingSystem"])
        self.assertEqual(data["description"], 'Копии </script><b>"дисков"</b>')
        self.assertIn('property="og:image" content="http://testserver/media/covers/', page)
        self.assertIn('property="og:description"', page)
        self.assertIn('hreflang="en" href="http://testserver/en/catalog/df/"', page)
        self.assertIn('hreflang="x-default"', page)


@override_settings(PAYMENTS_PROVIDER="demo", PAYMENTS_CURRENCY="EUR", DEBUG=True)
class GuestCheckoutTests(TestCase):
    def setUp(self):
        cache.clear()
        self.product = Product.objects.create(kind="software", slug="df", title="DiskForge", short_description="s",
                                              description="d", price=Decimal("25"), is_published=True)
        self.product.file.name = "downloads/x.bin"
        self.product.save()
        self.url = reverse("payments:guest_checkout", args=["df"])

    def test_dialog_for_anonymous(self):
        page = self.client.get(self.product.get_absolute_url())
        self.assertContains(page, 'data-open-dialog="pay-dialog"')
        self.assertContains(page, self.url)
        self.assertContains(page, 'name="email"')
        self.assertNotContains(page, "Войдите, чтобы купить")

    def test_new_email_creates_account_and_goes_to_payment(self):
        r = self.client.post(self.url, {"email": "New.Buyer@Example.com", "accept_terms": "on", "method": "card"})
        user = User.objects.get(email="new.buyer@example.com")
        self.assertFalse(user.has_usable_password())
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)
        order = Order.objects.get(user=user)
        self.assertEqual(r.status_code, 302)
        self.assertIn(str(order.pk), r.url)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("/accounts/password/reset/", mail.outbox[0].body)

    def test_invoice_method(self):
        from payments.models import InvoiceSettings

        InvoiceSettings.objects.create(pk=1, enabled=True, payoneer_email="p@example.com")
        r = self.client.post(self.url, {"email": "a@example.com", "accept_terms": "on", "method": "invoice"})
        self.assertRedirects(r, reverse("payments:invoice_request", args=["df"]), fetch_redirect_response=False)

    @override_settings(DEBUG=True, PAYMENTS_PROVIDER="demo")
    def test_existing_email_buys_without_login(self):
        old = User.objects.create_user("old", "old@example.com", "S3cure-pass!")
        Order.objects.create(user=old, product=self.product, amount=1, currency="UAH", provider="invoice",
                             status="cancelled")
        r = self.client.post(self.url, {"email": "OLD@example.com", "accept_terms": "on", "method": "card"})
        # В чужую учётную запись не входим, заказ — на неё
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(User.objects.count(), 1)
        order = Order.objects.get(user=old, provider="demo")
        self.assertIn(str(order.pk), r.url)
        # Гость видит только свой заказ, не чужие и не кабинет
        other = Order.objects.get(provider="invoice")
        self.assertIn(reverse("accounts:login"), self.client.get(reverse("payments:result", args=[other.pk])).url)
        self.assertIn(reverse("accounts:login"), self.client.get(reverse("accounts:cabinet")).url)
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("payments:demo_checkout", args=[order.pk]), {"action": "pay"})
        page = self.client.get(reverse("payments:result", args=[order.pk]))
        self.assertContains(page, "Письмо со ссылками на скачивание")
        self.assertNotContains(page, reverse("catalog:download", args=["df"]))
        # Письмо о покупке — владельцу e-mail, один раз; ссылка скачивает без входа
        self.assertEqual([m.to for m in mail.outbox], [["old@example.com"]])
        body = mail.outbox[0].body
        self.assertIn("DiskForge", body)
        self.assertNotIn("/accounts/password/reset/", body)  # пароль у владельца уже есть
        link = next(line.strip() for line in body.splitlines() if "/payments/download/" in line)
        path = link.split("://", 1)[1].split("/", 1)[1]
        self.assertEqual(self.client.get("/" + path).status_code, 200 if self.product.file.storage.exists(
            self.product.file.name) else 404)
        with self.captureOnCommitCallbacks(execute=True):
            order.save()
        self.assertEqual(len(mail.outbox), 1)
        # Уже купленное — просим войти
        r = self.client.post(self.url, {"email": "old@example.com", "accept_terms": "on", "method": "card"})
        self.assertIn(reverse("accounts:login"), r.url)

    @override_settings(DEBUG=True, PAYMENTS_PROVIDER="demo")
    def test_new_buyer_gets_receipt_with_password_link_and_bad_token_404(self):
        self.client.post(self.url, {"email": "n@example.com", "accept_terms": "on", "method": "card"})
        order = Order.objects.get()
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("payments:demo_checkout", args=[order.pk]), {"action": "pay"})
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("/accounts/password/reset/", mail.outbox[0].body)
        self.assertIn("/payments/download/", mail.outbox[0].body)
        self.assertEqual(self.client.get(reverse("payments:license_download", args=["bad-token"])).status_code, 404)

    def test_terms_required_and_rate_limit(self):
        self.client.post(self.url, {"email": "t@example.com", "method": "card"})
        self.assertFalse(User.objects.filter(email="t@example.com").exists())
        for i in range(6):
            self.client.logout()
            self.client.post(self.url, {"email": f"u{i}@example.com", "accept_terms": "on", "method": "card"})
        self.assertEqual(User.objects.count(), 5)


class ProductLandingTests(TestCase):
    """Страница продукта как лендинг: блоки возможностей, видео, сравнение, вопросы, панель покупки."""

    def setUp(self):
        from django.utils import translation

        self.addCleanup(translation.activate, "ru")

    def _product(self, **kw):
        from catalog.models import Product

        data = dict(title="DiskForge", slug="df-land", kind="software", price=65, is_published=True)
        data.update(kw)
        return Product.objects.create(**data)

    def test_sections_render(self):
        self._product(
            highlights="Образы — полные и инкрементные\nDisk to Disk - клонирование",
            highlights_en="Images — full and incremental",
            video_url="https://youtu.be/dQw4w9WgXcQ",
            comparison="Редакция | Personal | Technician\nОфлайн | + | +\nКомпьютеры | Один | -",
            faq="Есть демо?\nДа, 14 дней.\n\nНужен интернет?\nТолько для обновлений.")
        html = self.client.get("/ru/catalog/df-land/").content.decode()
        self.assertIn('id="features"', html)
        self.assertIn("<h3>Disk to Disk</h3><p>клонирование</p>", html)
        self.assertIn("youtube-nocookie.com/embed/dQw4w9WgXcQ", html)
        self.assertIn('<th scope="col">Technician</th>', html)
        self.assertIn('<td class="yes">', html)
        self.assertIn('<td class="no">', html)
        self.assertIn("<summary>Нужен интернет?</summary>", html)
        self.assertIn('"FAQPage"', html)
        en = self.client.get("/en/catalog/df-land/").content.decode()
        self.assertIn("<h3>Images</h3>", en)
        self.assertIn("<summary>Есть демо?</summary>", en)  # нет перевода — русский

    def test_empty_product_has_no_landing_sections(self):
        self._product(features="Одна возможность")
        html = self.client.get("/ru/catalog/df-land/").content.decode()
        self.assertIn("<h3>Одна возможность</h3>", html)  # без блоков — главные возможности
        for marker in ('id="video"', 'id="compare"', 'id="faq"', "FAQPage", 'id="buy-bar"', "cta-band"):
            self.assertNotIn(marker, html)

    def test_video_url_parsing(self):
        p = self._product()
        for url, expected in [
            ("https://www.youtube.com/watch?v=abcdefghijk&t=10", "youtube-nocookie.com/embed/abcdefghijk"),
            ("https://www.youtube.com/shorts/abcdefghijk", "youtube-nocookie.com/embed/abcdefghijk"),
            ("https://vimeo.com/123456", "player.vimeo.com/video/123456"),
            ("https://example.com/video.mp4", ""),
        ]:
            p.video_url = url
            self.assertIn(expected, p.video_embed_url) if expected else self.assertEqual(p.video_embed_url, "")

    def test_diskforge_landing_migration_fills_empty_only(self):
        from importlib import import_module

        from django.apps import apps

        p = self._product(slug="diskforge", faq="Свой вопрос\nСвой ответ")
        import_module("catalog.migrations.0017_fill_diskforge_landing").fill(apps, None)
        p.refresh_from_db()
        self.assertIn("Technician", p.comparison)
        self.assertIn("Disk to Disk", p.highlights_en)
        self.assertEqual(p.faq, "Свой вопрос\nСвой ответ")


class ReviewTests(TestCase):
    def setUp(self):
        from django.utils import translation

        from catalog.models import Product

        self.addCleanup(translation.activate, "ru")
        self.paid = Product.objects.create(title="DiskForge", slug="df-rev", kind="software", price=65, is_published=True)
        self.free = Product.objects.create(title="MarineWorld", slug="mw-rev", kind="game", is_published=True)
        self.user = User.objects.create_user("fan", password="S3cure-pass!")

    def _post(self, product, **data):
        return self.client.post(f"/ru/catalog/{product.slug}/review/", data)

    def test_free_product_review_create_update_delete(self):
        from catalog.models import Review

        self.assertEqual(self._post(self.free, rating=5).status_code, 302)  # без входа — на страницу входа
        self.assertFalse(Review.objects.exists())
        self.client.force_login(self.user)
        self._post(self.free, rating=4, text="Хорошо")
        self._post(self.free, rating=5, text="Отлично")  # тот же человек — изменение, не второй отзыв
        review = Review.objects.get()
        self.assertEqual((review.rating, review.text, review.verified), (5, "Отлично", False))
        page = self.client.get("/ru/catalog/mw-rev/").content.decode()
        self.assertIn("Отлично", page)
        self.assertIn('"aggregateRating"', page)
        self.assertIn("rating-line", page)
        self.assertIn("rating-mini", self.client.get("/ru/catalog/").content.decode())
        self.client.post("/ru/catalog/mw-rev/review/delete/")
        self.assertFalse(Review.objects.exists())

    def test_paid_product_only_buyers_verified(self):
        from catalog.models import Review
        from payments.models import Order

        self.client.force_login(self.user)
        self._post(self.paid, rating=1, text="Не покупал")
        self.assertFalse(Review.objects.exists())
        Order.objects.create(user=self.user, product=self.paid, amount=65, status="paid")
        self._post(self.paid, rating=5, text="Купил, доволен")
        self.assertTrue(Review.objects.get().verified)
        self.assertIn("Подтверждённая покупка", self.client.get("/ru/catalog/df-rev/").content.decode())

    def test_rejects_bad_rating(self):
        from catalog.models import Review

        self.client.force_login(self.user)
        self._post(self.free, rating=9)
        self.assertFalse(Review.objects.exists())

    def test_dashboard_reply_hide_delete(self):
        from catalog.models import Review

        admin = User.objects.create_user("boss", password="S3cure-pass!")
        roles.set_role(admin, roles.ADMINS)
        review = Review.objects.create(product=self.free, user=self.user, rating=2, text="Вылетает")
        url = reverse("dashboard:reviews")
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(admin)
        self.assertContains(self.client.get(url), "Вылетает")
        self.client.post(url, {"review": review.pk, "action": "reply", "reply": "Исправим в 0.0.12"})
        self.assertContains(self.client.get("/ru/catalog/mw-rev/"), "Исправим в 0.0.12")
        self.client.post(url, {"review": review.pk, "action": "toggle"})
        self.assertNotContains(self.client.get("/ru/catalog/mw-rev/"), "Вылетает")
        self.client.post(url, {"review": review.pk, "action": "delete"})
        self.assertFalse(Review.objects.exists())
