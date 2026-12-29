import datetime
import hashlib
import hmac
import json
import shutil
import tempfile
import time
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone, translation

from catalog.models import (LicenseTerm, Product, ProductBundle, ProductEdition, SubscriptionGroup,
                            SubscriptionType)

from . import licensing
from .models import License, Order

MEDIA = tempfile.mkdtemp(prefix="tv-licensing-")


@override_settings(MEDIA_ROOT=MEDIA, DEBUG=True, PAYMENTS_PROVIDER="demo", PAYMENTS_CURRENCY="EUR")
class LicensingTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        cache.clear()
        self.addCleanup(translation.activate, "ru")
        self.user = User.objects.create_user("buyer", "b@example.com", "S3cure-pass!")
        self.year = LicenseTerm.objects.get(period="year")
        self.monthly = LicenseTerm.objects.create(name="Подписка на месяц", name_en="Monthly subscription",
                                                  period="month", period_count=1, auto_renew=True)
        self.product = Product.objects.create(kind="software", slug="df", title="DiskForge", price=Decimal("65"),
                                              is_published=True)
        self.product.file.save("df-lic.zip", ContentFile(b"x"))
        self.checkout = reverse("payments:checkout", args=["df"])
        self.download = reverse("catalog:download", args=["df"])

    def _buy(self, **post):
        self.client.force_login(self.user)
        self.client.post(self.checkout, post)
        order = Order.objects.filter(user=self.user).latest("pk")
        self.client.post(reverse("payments:demo_checkout", args=[order.pk]), {"action": "pay"})
        order.refresh_from_db()
        return order

    def test_add_period_handles_month_ends(self):
        start = timezone.make_aware(datetime.datetime(2026, 1, 31, 12))
        self.assertEqual(self.monthly.end_from(start).date(), datetime.date(2026, 2, 28))
        self.assertEqual(self.year.end_from(start).date(), datetime.date(2027, 1, 31))
        self.assertIsNone(LicenseTerm.objects.get(period="").end_from(start))

    def test_yearly_license_expires_and_can_be_renewed(self):
        Product.objects.filter(pk=self.product.pk).update(license_term=self.year)
        order = self._buy()
        lic = License.objects.get(order=order)
        self.assertFalse(lic.auto_renew)
        self.assertAlmostEqual((lic.expires_at - timezone.now()).days, 364, delta=2)
        self.assertEqual(self.client.get(self.download).status_code, 200)
        # Продлить раньше чем за 30 дней нельзя
        self.client.post(self.checkout)
        self.assertEqual(Order.objects.count(), 1)
        # За 10 дней до окончания — можно; новый срок начинается после текущего
        License.objects.filter(pk=lic.pk).update(expires_at=timezone.now() + datetime.timedelta(days=10))
        self.assertContains(self.client.get("/ru/catalog/df/"), "Продлите заранее")
        second = self._buy()
        new = License.objects.get(order=second)
        self.assertAlmostEqual((new.starts_at - timezone.now()).days, 9, delta=1)
        # Срок истёк — скачивание закрыто, на странице «Продлить», в кабинете — раздел истёкших
        License.objects.update(expires_at=timezone.now() - datetime.timedelta(days=1))
        self.assertNotEqual(self.client.get(self.download).status_code, 200)
        self.assertContains(self.client.get("/ru/catalog/df/"), "Срок вашей лицензии закончился")
        self.assertContains(self.client.get(reverse("accounts:cabinet")), "Срок лицензии закончился")

    def test_auto_renew_subscription_with_demo_and_cancel(self):
        Product.objects.filter(pk=self.product.pk).update(license_term=self.monthly)
        order = self._buy()
        self.assertTrue(order.recurring)
        self.assertEqual(order.subscription_id, f"demo-sub-{order.pk}")
        lic = License.objects.get(order=order)
        self.assertTrue(lic.auto_renew)
        self.assertAlmostEqual((lic.visible_expires_at - timezone.now()).days, 30, delta=2)
        cabinet = self.client.get(reverse("accounts:cabinet")).content.decode()
        self.assertIn("Подписка продлится", cabinet)
        self.assertIn(reverse("payments:cancel_subscription", args=[lic.pk]), cabinet)
        # Очередное списание продлевает на месяц (один раз на платёж)
        before = lic.expires_at
        licensing.renew_subscription("demo", order.subscription_id, "demo-renew-1", Decimal("65"), "EUR")
        licensing.renew_subscription("demo", order.subscription_id, "demo-renew-1", Decimal("65"), "EUR")
        lic.refresh_from_db()
        self.assertAlmostEqual((lic.expires_at - before).days, 30, delta=2)
        self.assertEqual(Order.objects.filter(renews=lic).count(), 1)
        # Отмена: действует до конца срока, без льготных дней
        visible = lic.visible_expires_at
        self.client.post(reverse("payments:cancel_subscription", args=[lic.pk]))
        lic.refresh_from_db()
        self.assertFalse(lic.auto_renew)
        self.assertEqual(lic.expires_at, visible)

    def test_refund_of_renewal_rewinds_one_period(self):
        Product.objects.filter(pk=self.product.pk).update(license_term=self.monthly)
        order = self._buy()
        lic = License.objects.get(order=order)
        renewal = licensing.renew_subscription("demo", order.subscription_id, "demo-renew-2", Decimal("65"), "EUR")
        lic.refresh_from_db()
        extended = lic.expires_at
        renewal.mark_refunded("r1")
        lic.refresh_from_db()
        self.assertAlmostEqual((extended - lic.expires_at).days, 30, delta=2)
        self.assertFalse(lic.revoked)
        order.mark_refunded("r2")
        lic.refresh_from_db()
        self.assertTrue(lic.revoked)

    def test_invoice_for_subscription_is_one_period(self):
        Product.objects.filter(pk=self.product.pk).update(license_term=self.monthly)
        self.product.refresh_from_db()
        fields = licensing.order_terms("invoice", self.product)
        self.assertEqual((fields["term"], fields["recurring"]), (self.monthly, False))
        self.assertFalse(licensing.order_terms("stripe", self.product)["recurring"])
        self.assertTrue(licensing.order_terms("paddle", self.product)["recurring"])

    @override_settings(PADDLE_API_KEY="pdl_sdbx_apikey_x", PADDLE_WEBHOOK_SECRET="whsec", PADDLE_SANDBOX=True)
    def test_paddle_recurring_checkout_and_webhooks(self):
        from .providers import PaddleProvider

        Product.objects.filter(pk=self.product.pk).update(license_term=self.monthly)
        self.product.refresh_from_db()
        order = Order.objects.create(user=self.user, product=self.product, amount=Decimal("9.99"), currency="EUR",
                                     provider="paddle", **licensing.order_terms("paddle", self.product))
        with mock.patch.object(PaddleProvider, "_api", return_value={"id": "txn_1"}) as api:
            PaddleProvider().start_checkout(order, mock.Mock())
        price = api.call_args[0][2]["items"][0]["price"]
        self.assertEqual(price["billing_cycle"], {"interval": "month", "frequency": 1})
        order.refresh_from_db()
        PaddleProvider.apply_transaction(order, {"id": "txn_1", "status": "completed", "currency_code": "EUR",
                                                 "subscription_id": "sub_1",
                                                 "items": [{"price": {"unit_price": {"amount": "999"}}}]})
        lic = License.objects.get(order=order)
        self.assertEqual((lic.subscription_id, lic.auto_renew), ("sub_1", True))

        def hook(event):
            body = json.dumps(event).encode()
            ts = str(int(time.time()))
            sig = hmac.new(b"whsec", f"{ts}:".encode() + body, hashlib.sha256).hexdigest()
            return self.client.post(reverse("paddle_webhook"), body, content_type="application/json",
                                    HTTP_PADDLE_SIGNATURE=f"ts={ts};h1={sig}")

        before = lic.expires_at
        renewal = {"event_type": "transaction.completed", "data": {
            "id": "txn_2", "status": "completed", "origin": "subscription_recurring", "subscription_id": "sub_1",
            "currency_code": "EUR", "custom_data": {"order_id": str(order.pk)},
            "items": [{"price": {"unit_price": {"amount": "999"}}}]}}
        self.assertEqual(hook(renewal).status_code, 200)
        hook(renewal)
        lic.refresh_from_db()
        self.assertGreater(lic.expires_at, before)
        renewal_order = Order.objects.get(provider_payment_id="txn_2")
        self.assertEqual((renewal_order.amount, renewal_order.renews), (Decimal("9.99"), lic))
        self.assertEqual(renewal_order.language, "ru")
        # Покупатель пользуется сайтом на английском: продление приходит без языка, но заказ помнит английский
        Order.objects.filter(pk=order.pk).update(language="en")
        renewal["data"]["id"] = "txn_3"
        hook(renewal)
        self.assertEqual(Order.objects.get(provider_payment_id="txn_3").language, "en")
        hook({"event_type": "subscription.canceled", "data": {"id": "sub_1"}})
        lic.refresh_from_db()
        self.assertFalse(lic.auto_renew)

    def test_subscription_types_groups_and_editions(self):
        home = SubscriptionGroup.objects.create(name="Для дома", name_en="For home", order=1)
        biz = SubscriptionGroup.objects.create(name="Для бизнеса", name_en="For business", order=2)
        personal = SubscriptionType.objects.create(name="Personal", group=home, description_en="One home PC",
                                                   term=self.year)
        tech = SubscriptionType.objects.create(name="Technician", group=biz, term=self.monthly,
                                               features_en="Portable license")
        ProductEdition.objects.create(product=self.product, subscription_type=personal, price=Decimal("65"),
                                      is_default=True)
        e_tech = ProductEdition.objects.create(product=self.product, subscription_type=tech, price=Decimal("15"))
        page = self.client.get("/en/catalog/df/").content.decode()
        self.assertIn('class="edition-group-title">For home', page)
        self.assertIn('class="edition-group-title">For business', page)
        self.assertLess(page.index("For home"), page.index("For business"))
        self.assertIn("One home PC", page)
        self.assertIn("Portable license", page)
        self.assertIn("Monthly subscription", page)
        # Переименование типа меняет название у всех продуктов
        tech.name = "Technician Pro"
        tech.save()
        self.assertIn("Technician Pro", self.client.get("/en/catalog/df/").content.decode())
        # Срок издания — из типа подписки
        order = self._buy(edition=e_tech.pk)
        self.assertEqual((order.term, order.recurring, order.edition_name), (self.monthly, True, "Technician Pro"))

    def test_panel_catalogs(self):
        admin = User.objects.create_superuser("admin", "a@example.com", "S3cure-pass!")
        self.client.force_login(admin)
        for section in ("types", "groups", "terms", "updates", "bundles"):
            self.assertEqual(self.client.get(reverse("dashboard:licensing", args=[section])).status_code, 200)
        self.assertEqual(self.client.get(reverse("dashboard:licenses")).status_code, 200)
        resp = self.client.post(reverse("dashboard:licensing_create", args=["terms"]),
                                {"name": "Навсегда+", "period": "", "period_count": 1, "auto_renew": "on", "order": 1})
        self.assertContains(resp, "только у срочной лицензии")
        self.client.post(reverse("dashboard:licensing_create", args=["terms"]),
                         {"name": "На 3 месяца", "period": "month", "period_count": 3, "order": 1, "is_active": "on"})
        term = LicenseTerm.objects.get(name="На 3 месяца")
        self.client.post(reverse("dashboard:licensing_edit", args=["terms", term.pk]),
                         {"name": "Квартал", "period": "month", "period_count": 3, "order": 1, "is_active": "on"})
        term.refresh_from_db()
        self.assertEqual(term.name, "Квартал")
        kind = SubscriptionType.objects.create(name="Business")
        ProductEdition.objects.create(product=self.product, subscription_type=kind, price=Decimal("5"))
        self.client.post(reverse("dashboard:licensing_delete", args=["types", kind.pk]))
        self.assertTrue(SubscriptionType.objects.filter(pk=kind.pk).exists())  # используется — не удалён
        # Издание без названия, но с типом
        resp = self.client.post(reverse("dashboard:product_edition_create", args=[self.product.pk]),
                                {"price": "7", "order": 1, "is_active": "on"})
        self.assertContains(resp, "выберите тип подписки")

    def test_bundle_purchase_gives_all_products(self):
        other = Product.objects.create(kind="software", slug="fm", title="Frame Meter", price=Decimal("20"),
                                       is_published=True)
        other.file.save("fm-lic.zip", ContentFile(b"y"))
        kind = SubscriptionType.objects.create(name="Technician", term=self.year)
        e = ProductEdition.objects.create(product=self.product, subscription_type=kind, price=Decimal("65"))
        bundle = ProductBundle.objects.create(title="Набор специалиста", title_en="Technician suite", slug="suite",
                                              price=Decimal("70"), subscription_type=kind, is_published=True)
        bundle.products.set([self.product, other])
        page = self.client.get("/en/catalog/bundles/suite/").content.decode()
        self.assertIn("Technician suite", page)
        self.assertIn("85", page)  # по отдельности
        self.assertIn("/en/catalog/bundles/suite/", self.client.get("/en/pricing/").content.decode())
        self.assertIn("/en/catalog/bundles/suite/", self.client.get("/en/catalog/fm/").content.decode())
        self.client.force_login(self.user)
        self.client.post(reverse("payments:bundle_checkout", args=["suite"]))
        order = Order.objects.get()
        self.assertEqual((order.bundle, order.product, order.amount, order.term), (bundle, None, Decimal("70"), self.year))
        self.assertEqual(order.item_title, "Technician suite")  # на языке страницы: последняя была /en/
        translation.activate("ru")
        self.assertEqual(order.item_title, "Набор специалиста")
        self.client.post(reverse("payments:demo_checkout", args=[order.pk]), {"action": "pay"})
        self.assertEqual(License.objects.filter(order=order).count(), 2)
        self.assertEqual(self.client.get(reverse("catalog:download", args=["fm"])).status_code, 200)
        self.assertEqual(self.product.purchased_edition_ids(self.user), {e.pk})
        self.assertContains(self.client.get(reverse("payments:result", args=[order.pk])), "Набор специалиста")
        self.client.post(reverse("payments:bundle_checkout", args=["suite"]))
        self.assertEqual(Order.objects.count(), 1)

    def test_purchase_email_is_fully_translated(self):
        bundle = ProductBundle.objects.create(title="Набор специалиста", title_en="Technician suite", slug="suite",
                                              price=Decimal("70"), term=self.monthly, is_published=True)
        bundle.products.set([self.product])
        self.client.force_login(self.user)
        with translation.override("en"):
            self.client.post(reverse("payments:bundle_checkout", args=["suite"]))
            order = Order.objects.get()
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(reverse("payments:demo_checkout", args=[order.pk]), {"action": "pay"})
        msg = mail.outbox[-1]
        self.assertIn("Technician suite", msg.subject)
        self.assertIn("Monthly subscription", msg.body)
        self.assertNotRegex(msg.subject + msg.body, "[А-Яа-я]")

    def test_panel_revoke_license(self):
        order = self._buy()
        lic = License.objects.get(order=order)
        admin = User.objects.create_superuser("admin", "a@example.com", "S3cure-pass!")
        self.client.force_login(admin)
        self.assertContains(self.client.get(reverse("dashboard:licenses") + "?q=buyer"), "DiskForge")
        self.client.post(reverse("dashboard:licenses"), {"license": lic.pk, "action": "revoke"})
        self.assertFalse(self.product.is_purchased_by(self.user))

    def test_guest_buys_bundle_by_email(self):
        other = Product.objects.create(kind="software", slug="fm", title="Frame Meter", price=Decimal("20"),
                                       is_published=True)
        bundle = ProductBundle.objects.create(title="Набор", slug="suite", price=Decimal("70"), is_published=True)
        bundle.products.set([self.product, other])
        self.assertContains(self.client.get("/ru/catalog/bundles/suite/"),
                            reverse("payments:guest_bundle_checkout", args=["suite"]))
        self.client.post(reverse("payments:guest_bundle_checkout", args=["suite"]),
                         {"email": "g@example.com", "accept_terms": "on", "method": "card"})
        order = Order.objects.get()
        self.assertEqual((order.bundle, order.user.email), (bundle, "g@example.com"))
        from django.core import mail

        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("payments:demo_checkout", args=[order.pk]), {"action": "pay"})
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("DiskForge", mail.outbox[0].body)
        self.assertIn("Frame Meter", mail.outbox[0].body)

    def test_bundle_separate_total_uses_edition_of_bundle_type(self):
        other = Product.objects.create(kind="software", slug="fm", title="Frame Meter", price=Decimal("20"),
                                       is_published=True)
        cheap = SubscriptionType.objects.create(name="Lite")
        pro = SubscriptionType.objects.create(name="Pro")
        ProductEdition.objects.create(product=self.product, subscription_type=cheap, price=Decimal("10"), is_default=True)
        ProductEdition.objects.create(product=self.product, subscription_type=pro, price=Decimal("90"))
        bundle = ProductBundle.objects.create(title="B", slug="b", price=Decimal("100"), subscription_type=pro)
        bundle.products.set([self.product, other])
        self.assertEqual(ProductBundle.objects.get(pk=bundle.pk).separate_total, Decimal("110"))


@override_settings(MEDIA_ROOT=MEDIA, DEBUG=True, PAYMENTS_PROVIDER="demo", PAYMENTS_CURRENCY="EUR")
class LicenseKeyTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("buyer", "b@example.com", "S3cure-pass!")
        self.product = Product.objects.create(kind="software", slug="df", title="DiskForge", price=Decimal("65"),
                                              is_published=True, license_devices=2)
        order = Order.objects.create(user=self.user, product=self.product, amount=Decimal("65"), currency="EUR",
                                     provider="demo")
        order.mark_paid("t")
        self.lic = License.objects.get(order=order)

    def api(self, action, **data):
        resp = self.client.post(f"/api/licenses/{action}/", json.dumps(data), content_type="application/json")
        return resp.status_code, resp.json()

    def test_key_format_and_limit_from_product(self):
        from .models import KEY_ALPHABET

        parts = self.lic.key.split("-")
        self.assertEqual([len(x) for x in parts], [5] * 5)
        self.assertTrue(set("".join(parts)) <= set(KEY_ALPHABET))
        self.assertEqual(self.lic.max_devices, 2)
        kind = SubscriptionType.objects.create(name="Tech", devices=5)
        e = ProductEdition.objects.create(product=self.product, subscription_type=kind, price=Decimal("90"))
        self.assertEqual(License.devices_limit_for(self.product, e), 5)

    def test_activate_check_limit_deactivate(self):
        key = self.lic.key.lower().replace("-", " ")
        status, data = self.api("activate", key=key, product="df", device_id="pc1", device_name="Office")
        self.assertEqual((status, data["valid"], data["devices"]), (200, True, {"used": 1, "max": 2}))
        self.assertEqual(self.api("activate", key=key, product="df", device_id="pc1")[1]["devices"]["used"], 1)
        self.api("activate", key=key, product="df", device_id="pc2")
        self.assertEqual(self.api("activate", key=key, product="df", device_id="pc3"), (403, {"valid": False, "error": "device_limit"}))
        self.assertEqual(self.api("check", key=key, product="df", device_id="pc3")[1]["error"], "not_activated")
        self.assertEqual(self.api("check", key=key, product="df", device_id="pc2")[0], 200)
        self.assertEqual(self.api("activate", key=key, product="other", device_id="pc2")[1]["error"], "wrong_product")
        self.assertEqual(self.api("activate", key="AAAAA-AAAAA-AAAAA-AAAAA-AAAAA", device_id="x")[1]["error"], "not_found")
        self.assertEqual(self.api("activate", key="", device_id="x")[1]["error"], "invalid_request")
        self.api("deactivate", key=key, device_id="pc1")
        self.assertEqual(self.api("activate", key=key, product="df", device_id="pc3")[0], 200)
        # Истёкшая и отозванная
        License.objects.filter(pk=self.lic.pk).update(expires_at=timezone.now() - datetime.timedelta(days=1))
        self.assertEqual(self.api("check", key=key, product="df", device_id="pc2")[1]["error"], "expired")
        License.objects.filter(pk=self.lic.pk).update(revoked=True)
        self.assertEqual(self.api("check", key=key, product="df", device_id="pc2")[1]["error"], "revoked")

    def test_rate_limit(self):
        for _i in range(60):
            self.api("check", key="x", device_id="y")
        self.assertEqual(self.api("check", key="x", device_id="y")[0], 429)

    def test_cabinet_shows_key_and_removes_device(self):
        self.api("activate", key=self.lic.key, product="df", device_id="pc1", device_name="Office")
        self.client.force_login(self.user)
        page = self.client.get(reverse("accounts:cabinet")).content.decode()
        self.assertIn(self.lic.key, page)
        self.assertIn("Office", page)
        act = self.lic.activations.get()
        other = User.objects.create_user("x", "x@example.com", "S3cure-pass!")
        self.client.force_login(other)
        self.assertEqual(self.client.post(reverse("payments:remove_device", args=[act.pk])).status_code, 404)
        self.client.force_login(self.user)
        self.client.post(reverse("payments:remove_device", args=[act.pk]))
        self.assertFalse(self.lic.activations.exists())

    def test_key_in_purchase_email_and_panel(self):
        from django.core import mail

        order = Order.objects.create(user=self.user, product=self.product, amount=Decimal("65"), currency="EUR",
                                     provider="demo")
        with self.captureOnCommitCallbacks(execute=True):
            order.mark_paid("t2")
        new = License.objects.get(order=order)
        self.assertIn(new.key, mail.outbox[-1].body)
        self.assertNotEqual(new.key, self.lic.key)
        admin = User.objects.create_superuser("admin", "a@example.com", "S3cure-pass!")
        self.client.force_login(admin)
        self.assertContains(self.client.get(reverse("dashboard:licenses") + "?q=" + new.key.lower()), new.key)
        self.api("activate", key=new.key, product="df", device_id="pc1")
        self.client.post(reverse("dashboard:licenses"), {"license": new.pk, "action": "reset"})
        self.assertFalse(new.activations.exists())
