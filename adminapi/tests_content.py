"""Управление сайтом из программы: разделы Панели, формы, картинки, большие файлы, действия и права."""
import io
import json
import os
import shutil
import tempfile
from decimal import Decimal

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.forms.models import model_to_dict
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from accounts import roles
from accounts.models import Role
from catalog.models import (Product, ProductBundle, ProductEdition, ProductImage,
                            ProductTopic, Review, SubscriptionGroup, SubscriptionType, Upload)
from core.models import HomeSettings, Page, SiteContent
from diskforge_licensing.models import LicenseOrder
from forum.models import Category, Subforum, Topic
from news.models import Campaign, News, Subscriber
from payments.models import InvoiceSettings, PaddleKeys, PaymentSettings, PromoCode, Sale

from .models import AdminDevice, AdminLog
from .sections import SECTIONS
from .tests import ApiTestCase


def png(color="red", side=40, fmt="PNG"):
    buf = io.BytesIO()
    Image.new("RGB", (side, side), color).save(buf, fmt)
    return SimpleUploadedFile("shot.png", buf.getvalue(), "image/png")


class ContentTestCase(ApiTestCase):
    def setUp(self):
        super().setUp()
        media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)
        self.media = media
        self.sign_in("boss")

    def url(self, name, *args, **query):
        return reverse(f"adminapi:{name}", args=args, query=query or None)

    def load(self, key, **query):
        resp = self.request("get", self.url("section_form", key, **query))
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()

    def request(self, method, url, data=None, **kw):
        headers = {"Authorization": f"Bearer {self.token}", **kw.pop("headers", {})}
        if method != "get":
            kw.setdefault("content_type", "application/json")
        with self.captureOnCommitCallbacks(execute=True):
            return getattr(self.client, method)(url, data, secure=True, headers=headers, **kw)

    def save(self, key, values=None, files=None, clear=(), original=None, **query):
        url = self.url("section_form", key, **query)
        data = {"values": values or {}, "clear": list(clear), "original": original or {}}
        if files is None:
            return self.request("post", url, data)
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(url, {"data": json.dumps(data), **files}, secure=True,
                                    headers={"Authorization": f"Bearer {self.token}"})

    def act(self, key, name, pk="", text="", confirmed=False, **query):
        return self.request("post", self.url("section_action", key, **query),
                            {"id": str(pk), "action": name, "text": text, "confirmed": confirmed})

    def rows(self, key, **query):
        resp = self.request("get", self.url("section_items", key, **query))
        self.assertEqual(resp.status_code, 200, (key, resp.content))
        return resp.json()


class EverySectionTests(ContentTestCase):
    """Обход всех разделов: каждый список и каждая форма открываются, сохранение без правок ничего не меняет."""

    def setUp(self):
        super().setUp()
        p, now = self.product, timezone.now()
        other = Product.objects.create(kind="game", slug="g", title="Game", price=Decimal("5"), short_description="s",
                                       description="Абзац\r\n\r\n## Заголовок", is_published=True)
        cat = Category.objects.create(title="Cat", slug="cat-1")
        sub = Subforum.objects.create(category=cat, title="Sub", slug="sub-1")
        Topic.objects.create(subforum=sub, author=self.buyer, title="Topic")
        ProductTopic.objects.create(product=p, title="T", slug="t", body="b")
        ProductEdition.objects.create(product=p, name="Pro", price=Decimal("10"))
        ProductImage.objects.create(product=p, image="covers/a.webp", thumb="covers/a.webp")
        p.alpha_testers.add(self.buyer)
        Review.objects.create(product=p, user=self.buyer, rating=4, text="ok")
        sale = Sale.objects.create(title_ru="Sale", percent=10, ends_at=now + timezone.timedelta(days=1))
        sale.products.add(p)
        PromoCode.objects.create(code="WINTER", percent=5)
        news = News.objects.create(slug="n", title_ru="News", body_ru="b")
        Campaign.objects.create(slug="c", subject_ru="Mail", body_ru="b", news=news)
        Subscriber.objects.create(email="sub@example.com", confirmed=True)
        bundle = ProductBundle.objects.create(title="Set", slug="set", price=Decimal("9"))
        bundle.products.set([p, other])
        group = SubscriptionGroup.objects.create(name="Home")
        SubscriptionType.objects.create(name="Personal test", group=group)
        LicenseOrder.objects.create(external_order_id="manual-1", customer="Client", email="c@example.com",
                                    edition="technician", expires_on=now.date() + timezone.timedelta(days=30))
        os.makedirs(os.path.join(self.media, "downloads"))
        open(os.path.join(self.media, "downloads", "old.zip"), "wb").close()

    def test_all_sections_open_and_unchanged_save_keeps_data(self):
        menu = {s["key"]: s for s in self.get("sections").json()["sections"]}
        self.assertEqual(set(menu), {k for k, s in SECTIONS.items() if s.group})
        for key, section in SECTIONS.items():
            query = {"parent": self.product.pk} if section.parent else {}
            with self.subTest(section=key):
                if section.items is None:
                    self.assertTrue(menu[key]["single"])
                    before = self.load(key)
                    self.assertEqual(self.save(key).status_code, 200)
                    self.assertEqual(self.load(key)["fields"], before["fields"])
                    continue
                data = self.rows(key, **query)
                self.assertTrue(data["items"] or key == "sources", key)
                if section.create:
                    self.assertTrue(self.load(key, **query)["fields"])
                if section.edit and key != "paddle":
                    for row in data["items"]:
                        before = self.load(key, id=row["id"])
                        resp = self.save(key, id=row["id"])
                        self.assertEqual(resp.status_code, 200, (key, row["title"], resp.content.decode()))
                        self.assertEqual(self.load(key, id=row["id"])["fields"], before["fields"])

    def test_deleting(self):
        for key, model in {"pages": Page, "guides": ProductTopic, "editions": ProductEdition, "sales": Sale,
                           "promos": PromoCode, "news": News, "campaigns": Campaign, "topics": Topic,
                           "subforums": Subforum, "categories": Category, "bundles": ProductBundle}.items():
            with self.subTest(section=key):
                pk = model.objects.order_by("-pk").first().pk
                resp = self.act(key, "remove_record", pk)
                self.assertEqual(resp.status_code, 200, resp.content.decode())
                self.assertTrue(resp.json()["messages"])
                self.assertFalse(model.objects.filter(pk=pk).exists())


class HomeAndSiteTests(ContentTestCase):
    def test_home_text_and_image(self):
        fields = {f["name"]: f for f in self.load("home")["fields"]}
        self.assertEqual((fields["title_ru"]["lang"], fields["title_uk"]["lang"], fields["show_stats"]["type"],
                          fields["hero_image"]["type"]), ("ru", "uk", "bool", "image"))
        resp = self.save("home", {"title_ru": "Новый заголовок", "show_forum": False}, {"hero_image": png()})
        self.assertEqual(resp.status_code, 200, resp.content)
        home = HomeSettings.load()
        self.assertEqual((home.title_ru, home.show_forum, home.show_stats), ("Новый заголовок", False, True))
        self.assertTrue(os.path.exists(home.hero_image.path))
        self.assertContains(self.client.get("/ru/", secure=True), "Новый заголовок")
        self.assertIn("http", {f["name"]: f for f in self.load("home")["fields"]}["hero_image"]["url"])
        self.assertEqual(self.save("home", clear=["hero_image"]).status_code, 200)
        self.assertFalse(HomeSettings.load().hero_image)
        entry = AdminLog.objects.filter(action="content").last()
        self.assertEqual((entry.target, entry.details), ("home", "hero_image, show_forum, title_ru"))

    def test_built_in_texts_and_images(self):
        page = self.client.get("/ru/", secure=True)
        self.assertContains(page, "Напрямую от разработчика")
        self.assertContains(page, "logo-header-dark")
        self.assertContains(self.client.get("/en/", secure=True), "logo-header-dark")
        resp = self.save("site", {"perk1_title_ru": "Свой <b>текст</b>", "perk1_title_en": "Own text",
                                  "menu_support_ru": "Помощь"}, {"logo_dark": png()})
        self.assertEqual(resp.status_code, 200, resp.content)
        page = self.client.get("/ru/", secure=True)
        self.assertContains(page, "Свой &lt;b&gt;текст&lt;/b&gt;")
        self.assertContains(page, "/covers/site/logo_dark-")
        self.assertNotContains(page, "logo-header-dark")
        self.assertContains(page, "Помощь</a>")
        self.assertContains(self.client.get("/en/", secure=True), "Own text")
        self.assertContains(self.client.get("/uk/", secure=True), "Свой &lt;b&gt;")
        name = SiteContent.load().images["logo_dark"]
        self.assertEqual(self.save("site", {"perk1_title_ru": "", "perk1_title_en": ""}, clear=["logo_dark"]).status_code, 200)
        self.assertFalse(os.path.exists(os.path.join(self.media, name)))
        page = self.client.get("/ru/", secure=True)
        self.assertContains(page, "Напрямую от разработчика")
        self.assertContains(page, "logo-header-dark")

    def test_panel_page_for_built_in_texts(self):
        self.client.force_login(self.staff)
        roles.set_role(self.staff, "admins")
        self.assertContains(self.client.get(reverse("dashboard:site_content"), secure=True), "perk1_title_ru")

    def test_not_an_image_and_field_errors(self):
        bad = SimpleUploadedFile("x.png", b"<svg onload=alert(1)>", "image/png")
        resp = self.save("site", files={"logo_dark": bad})
        self.assertEqual((resp.status_code, list(resp.json()["errors"])), (400, ["logo_dark"]))
        resp = self.save("home", {"button1_url": "javascript:alert(1)"})
        self.assertEqual((resp.json()["error"], list(resp.json()["errors"])), ("invalid", ["button1_url"]))
        self.assertEqual(HomeSettings.load().button1_url, "")

    def test_edit_made_on_site_is_not_overwritten(self):
        HomeSettings(title_ru="Правка коллеги").save()
        resp = self.save("home", {"title_ru": "Моя"}, original={"title_ru": ""})
        self.assertEqual((resp.status_code, resp.json()["error"]), (409, "stale"))
        # Другое поле сохраняется, правка коллеги остаётся
        self.assertEqual(self.save("home", {"eyebrow_ru": "Моя"}, original={"eyebrow_ru": ""}).status_code, 200)
        home = HomeSettings.load()
        self.assertEqual((home.title_ru, home.eyebrow_ru), ("Правка коллеги", "Моя"))

    def test_bad_requests(self):
        self.assertEqual(self.save("home", {"festive_effect": "snow"}).status_code, 400)
        self.assertEqual(self.save("home", {"title_ru": 5}).status_code, 400)
        self.assertEqual(self.save("home", {"show_stats": "off"}).status_code, 400)
        self.assertEqual(self.request("post", self.url("section_form", "home"), {"values": []}).status_code, 400)
        self.assertEqual(self.request("post", self.url("section_form", "home"), b"junk",
                                      content_type="multipart/form-data").status_code, 400)
        self.assertEqual(self.request("get", self.url("section_items", "nope")).status_code, 404)
        self.assertEqual(self.request("get", self.url("section_items", "editions")).status_code, 400)
        self.assertEqual(self.request("get", self.url("section_form", "pages", id="abc")).status_code, 404)


class ProductTests(ContentTestCase):
    def upload(self, name, content, chunk=None):
        resp = self.request("post", self.url("upload_create"), {"filename": name, "size": len(content)})
        self.assertEqual(resp.status_code, 200, resp.content)
        state = resp.json()
        step = state["chunk_size"]
        for offset in range(0, len(content), step):
            resp = self.request("post", self.url("upload_chunk", state["id"]), content[offset:offset + step],
                                content_type="application/octet-stream", headers={"X-Upload-Offset": str(offset)})
            self.assertEqual(resp.status_code, 200, resp.content)
        return state["id"]

    @override_settings(UPLOAD_CHUNK_SIZE=1000)
    def test_product_with_big_file_cover_and_screenshots(self):
        upload = self.upload("setup.exe", b"x" * 2500)
        self.assertTrue(self.request("get", self.url("upload_detail", upload)).json()["complete"])
        fields = {f["name"]: f for f in self.load("products", id=self.product.pk)["fields"]}
        self.assertEqual((fields["file"]["type"], fields["file"]["upload_field"]), ("upload", "upload_id"))
        self.assertNotIn("upload_id", fields)
        resp = self.save("products", {"title": "Tool 2", "upload_id": upload},
                         {"cover": png(), "screenshots": [png("blue"), png("green")]}, id=self.product.pk)
        self.assertEqual(resp.status_code, 200, resp.content)
        p = Product.objects.get(pk=self.product.pk)
        self.assertEqual((p.title, p.slug, p.file.name, p.file.size), ("Tool 2", "tool", "downloads/setup.exe", 2500))
        self.assertEqual((bool(p.cover), p.images.count(), p.price), (True, 2, Decimal("10")))
        self.assertFalse(Upload.objects.exists())
        # Прямой адрес установочного файла не выдаётся
        file = {f["name"]: f for f in self.load("products", id=p.pk)["fields"]}["file"]
        self.assertEqual((file["file"], file["url"]), ("setup.exe", ""))
        self.assertNotIn("downloads/setup.exe", json.dumps(self.rows("products")))
        # Используемый файл не удаляется, скриншоты переставляются и удаляются
        self.assertEqual(self.act("files", "delete", "file:setup.exe").status_code, 409)
        first, second = p.images.all()
        self.assertEqual(self.act("screenshots", "down", first.pk, parent=p.pk).status_code, 200)
        self.assertEqual(list(p.images.all()), [second, first])
        self.assertEqual(self.act("screenshots", "delete", first.pk, parent=p.pk).status_code, 200)
        self.assertEqual(p.images.count(), 1)

    def test_unfinished_and_foreign_upload(self):
        resp = self.request("post", self.url("upload_create"), {"filename": "a.exe", "size": 5000})
        upload = resp.json()["id"]
        resp = self.save("products", {"upload_id": upload}, id=self.product.pk)
        self.assertEqual((resp.status_code, list(resp.json()["errors"])), (400, ["file"]))
        boss = self.token
        roles.set_role(self.staff, "admins")
        self.sign_in("staff")
        self.assertEqual(self.request("get", self.url("upload_detail", upload)).status_code, 404)
        self.token = boss
        self.assertEqual(self.request("delete", self.url("upload_detail", upload)).status_code, 200)
        self.assertFalse(Upload.objects.exists())
        self.assertEqual(self.request("post", self.url("upload_create"), {"filename": "a", "size": 0}).status_code, 400)

    def test_create_product_edition_and_testers(self):
        resp = self.save("products", {"title": "New App", "kind": "software", "short_description": "s",
                                      "description": "d", "price": "20"})
        self.assertEqual(resp.status_code, 200, resp.content)
        p = Product.objects.get(pk=resp.json()["id"])
        self.assertEqual(p.slug, "new-app")
        resp = self.save("editions", {"name": "Pro", "price": "15"}, parent=p.pk)
        self.assertEqual(resp.status_code, 200, resp.content)
        p.refresh_from_db()
        self.assertEqual(p.price, Decimal("15"))  # цена продукта — от издания, как в Панели
        self.assertEqual(self.act("testers", "beta", text="buyer", parent=p.pk).status_code, 200)
        self.assertEqual(self.rows("testers", parent=p.pk)["items"][0]["id"], f"beta:{self.buyer.pk}")
        self.assertEqual(self.act("testers", "remove", f"beta:{self.buyer.pk}", parent=p.pk).status_code, 200)
        self.assertFalse(p.beta_testers.exists())
        self.assertEqual(self.act("testers", "beta", text="nobody", parent=p.pk).status_code, 409)

    def test_product_with_orders_is_not_deleted(self):
        self.order()
        self.assertEqual(self.act("products", "remove_record", self.product.pk).status_code, 409)
        self.assertTrue(Product.objects.filter(pk=self.product.pk).exists())

    def test_unused_files(self):
        os.makedirs(os.path.join(self.media, "downloads"))
        path = os.path.join(self.media, "downloads", "old.zip")
        open(path, "wb").close()
        self.assertEqual(self.act("files", "delete", "file:../old.zip").status_code, 409)
        self.assertEqual(self.act("files", "delete_unused").status_code, 200)
        self.assertFalse(os.path.exists(path))


class NewsAndPeopleTests(ContentTestCase):
    def test_news_from_release_and_campaign(self):
        draft = {f["name"]: f.get("value") for f in self.load("news", release=self.product.pk)["fields"]}
        self.assertIn("Tool 1.0", draft["title_ru"])
        resp = self.save("news", {"is_published": True}, {"image": png()}, release=self.product.pk)
        self.assertEqual(resp.status_code, 200, resp.content)
        news = News.objects.get()
        self.assertEqual((news.title_ru, news.is_published, news.product), (draft["title_ru"], True, self.product))
        resp = self.save("campaigns", {}, news=news.pk)
        campaign = Campaign.objects.get(pk=resp.json()["id"])
        self.assertEqual(self.act("campaigns", "send", campaign.pk, confirmed=True).status_code, 409)  # некому
        Subscriber.objects.create(email="sub@example.com", confirmed=True)
        self.assertEqual(self.act("campaigns", "send", campaign.pk).status_code, 400)  # без подтверждения
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(self.act("campaigns", "send", campaign.pk, confirmed=True).status_code, 200)
        self.assertEqual([m.to for m in mail.outbox], [["sub@example.com"]])
        self.assertEqual(self.act("campaigns", "send", campaign.pk, confirmed=True).status_code, 409)

    def test_reviews_users_devices(self):
        review = Review.objects.create(product=self.product, user=self.buyer, rating=2, text="bad")
        self.assertEqual(self.act("reviews", "reply", review.pk, "Исправим").status_code, 200)
        self.assertEqual(self.act("reviews", "toggle", review.pk).status_code, 200)
        review.refresh_from_db()
        self.assertEqual((review.reply, review.is_published), ("Исправим", False))
        self.assertEqual(self.rows("reviews", hidden=1)["total"], 1)

        self.assertEqual(self.act("users", "role:testers", self.buyer.pk).status_code, 200)
        self.assertEqual(roles.get_role(type(self.buyer).objects.get(pk=self.buyer.pk)).key, "testers")
        self.assertEqual(self.act("users", "role:players", self.boss.pk).status_code, 409)

        self.assertEqual(self.login("staff").status_code, 200)
        device = AdminDevice.objects.get(user=self.staff)
        self.assertEqual(self.act("devices", "revoke", device.pk).status_code, 200)
        device.refresh_from_db()
        self.assertIsNotNone(device.revoked_at)
        own = AdminDevice.objects.get(user=self.boss)
        self.assertEqual(self.act("devices", "revoke", own.pk).status_code, 409)

    def test_roles(self):
        resp = self.save("roles", {"title": "Press", "can_see_test_builds": True})
        role = Role.objects.get(pk=resp.json()["id"])
        self.assertTrue(role.can_see_test_builds)
        self.assertEqual(self.act("roles", "remove_record", role.pk).status_code, 200)
        admins = Role.objects.get(group__name="admins")
        self.assertEqual(self.act("roles", "remove_record", admins.pk).status_code, 409)
        resp = self.save("roles", {"can_access_dashboard": False}, id=admins.pk)
        admins.refresh_from_db()
        self.assertTrue(admins.can_access_dashboard)

    def test_subscription_type_in_use(self):
        kind = SubscriptionType.objects.create(name="Unique type")
        ProductEdition.objects.create(product=self.product, subscription_type=kind, price=Decimal("1"))
        self.assertEqual(self.act("types", "remove_record", kind.pk).status_code, 409)
        self.assertEqual(self.save("types", {"name": "Renamed"}, id=kind.pk).status_code, 200)
        kind.refresh_from_db()
        self.assertEqual(kind.name, "Renamed")


class PaymentAccessTests(ContentTestCase):
    KEY = "pdl_sdbx_apikey_SECRETVALUE1234"

    def test_paddle_keys_are_never_returned(self):
        keys = PaddleKeys(mode="sandbox")
        keys.api_key, keys.client_token, keys.webhook_secret = self.KEY, "test_token9876", "pdl_ntfset_hidden5555"
        keys.save()
        text = json.dumps([self.rows("paddle"), self.load("paddle", id="sandbox"), self.load("paddle", id="live")])
        for secret in (self.KEY, "SECRETVALUE", "1234", "test_token", "9876", "hidden", "5555"):
            self.assertNotIn(secret, text)
        field = self.load("paddle", id="sandbox")["fields"][0]
        self.assertEqual((field["type"], field["value"], bool(field["placeholder"])), ("password", "", True))
        # Пустые поля сохранённые ключи не стирают
        self.assertEqual(self.save("paddle", id="sandbox").status_code, 200)
        self.assertEqual(PaddleKeys.objects.get(mode="sandbox").api_key, self.KEY)
        resp = self.save("paddle", {"client_token": "live_wrong"}, id="sandbox")
        self.assertEqual((resp.status_code, list(resp.json()["errors"])), (400, ["client_token"]))
        self.assertEqual(self.save("paddle", {"client_token": "test_changed"}, id="sandbox").status_code, 200)
        self.assertEqual(PaddleKeys.objects.get(mode="sandbox").client_token, "test_changed")
        self.assertNotIn("test_changed", str(list(AdminLog.objects.values_list())))

    def test_paddle_is_for_superuser_only(self):
        roles.set_role(self.staff, "admins")
        self.sign_in("staff")
        self.assertNotIn("paddle", [s["key"] for s in self.get("sections").json()["sections"]])
        self.assertEqual(self.request("get", self.url("section_items", "paddle")).status_code, 403)
        self.assertEqual(self.request("get", self.url("section_form", "paddle", id="live")).status_code, 403)
        self.assertEqual(self.act("paddle", "delete", "live").status_code, 403)
        # Остальное сотруднику доступно, как в Панели; в журнале — только свои записи
        self.assertEqual(self.save("home", {"title_ru": "x"}).status_code, 200)
        self.assertEqual({r["subtitle"].split(" ")[0] for r in self.rows("log")["items"]}, {"staff"})

    def test_no_access_without_rights(self):
        roles.set_role(self.staff, "admins")
        self.sign_in("staff")
        self.assertEqual(self.request("get", self.url("section_form", "home")).status_code, 200)
        roles.set_role(self.staff, "players")
        self.assertEqual(self.request("get", self.url("section_form", "home")).status_code, 403)
        self.assertEqual(self.save("home", {"title_ru": "x"}).status_code, 403)
        self.token = ""
        for name, args in (("sections", []), ("section_items", ["pages"]), ("section_form", ["home"])):
            self.assertEqual(self.request("get", self.url(name, *args)).status_code, 401)
        self.assertEqual(self.save("home", {"title_ru": "x"}).status_code, 401)
        self.assertEqual(self.request("post", self.url("upload_create"), {"filename": "a", "size": 1}).status_code, 401)

    def test_payment_settings(self):
        resp = self.save("payment_methods", {"currency": "EUR"})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(PaymentSettings.load().currency, "EUR")
        resp = self.save("invoice_settings", {"enabled": True})
        self.assertEqual((resp.status_code, bool(resp.json()["form_errors"])), (400, True))
        self.assertFalse(InvoiceSettings.load().enabled)
        self.assertNotIn("IBAN-1", str(self.save("invoice_settings", {"bank_details_eur": "IBAN-1"}).json()))
        self.assertNotIn("IBAN-1", str(list(AdminLog.objects.values_list())))


class SettingsUntouchedTests(ContentTestCase):
    def test_empty_save_does_not_change_other_settings_of_the_same_row(self):
        HomeSettings(title_ru="T", festive_effect="confetti", festive_scope="home").save()
        before = model_to_dict(HomeSettings.load())
        self.assertEqual(self.save("festive", {"festive_intensity": "high"}).status_code, 200)
        self.assertEqual(model_to_dict(HomeSettings.load()), {**before, "festive_intensity": "high"})
