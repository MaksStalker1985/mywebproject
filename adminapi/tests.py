"""API программы администратора: вход и токены, права, заказы, лицензии, DiskForge, обращения, журнал."""
import datetime
import os
import shutil
import tempfile
from decimal import Decimal
from unittest import mock

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.contrib.auth.models import Permission, User
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts import roles
from catalog.models import Product, ProductEdition
from core.models import ContactMessage
from diskforge_licensing.models import IssuedLicense, LicenseOrder
from payments.models import Invoice, License, LicenseActivation, Order, PaddleKeys

from . import auth
from .models import IDLE_DAYS, AdminDevice, AdminLog

PASSWORD = "S3cure-pass!"


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ApiTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.boss = User.objects.create_superuser("boss", "boss@example.com", PASSWORD)
        self.staff = User.objects.create_user("staff", "s@example.com", PASSWORD, is_staff=True)
        self.buyer = User.objects.create_user("buyer", "b@example.com", PASSWORD)
        self.product = Product.objects.create(kind="software", slug="tool", title="Tool", price=Decimal("10"),
                                              short_description="s", description="d", is_published=True)
        self.token = ""

    def order(self, **kw):
        return Order.objects.create(**{"user": self.buyer, "product": self.product, "amount": Decimal("10"),
                                       "currency": "USD", "provider": "demo", "provider_payment_id": "txn_1", **kw})

    def call(self, method, name, data=None, *args, token=None, **extra):
        token = self.token if token is None else token
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        kwargs = {"secure": True, "headers": headers, **extra}
        url = reverse(f"adminapi:{name}", args=args)
        with self.captureOnCommitCallbacks(execute=True):
            if method == "GET":
                return self.client.get(url, data or {}, **kwargs)
            return self.client.post(url, data or {}, content_type="application/json", **kwargs)

    def get(self, name, data=None, *args, **kw):
        return self.call("GET", name, data, *args, **kw)

    def post(self, name, data=None, *args, **kw):
        return self.call("POST", name, data, *args, **kw)

    def login(self, user="staff", password=PASSWORD, **kw):
        return self.post("login", {"username": user, "password": password, "device_name": "PC-1"}, token="", **kw)

    def sign_in(self, user="staff"):
        self.token = self.login(user).json()["token"]


class LoginTests(ApiTestCase):
    def test_login_returns_token_and_stores_only_hash(self):
        resp = self.login()
        data = resp.json()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual((data["me"]["username"], data["me"]["device"]["name"]), ("staff", "PC-1"))
        self.assertFalse(data["me"]["permissions"]["diskforge_view"])
        device = AdminDevice.objects.get()
        self.assertEqual(len(device.token_hash), 64)
        for value in AdminDevice.objects.values_list().get():
            self.assertNotIn(data["token"], str(value))
        self.assertNotIn("sessionid", resp.cookies)
        self.assertEqual(resp["Cache-Control"], "no-store")
        self.assertEqual(self.get("me", token=data["token"]).json()["username"], "staff")
        self.assertEqual(AdminLog.objects.get().action, "login")

    def test_wrong_password_and_no_access(self):
        self.assertEqual(self.login(password="nope").status_code, 401)
        self.assertEqual(self.login("nobody").status_code, 401)
        self.assertEqual(self.login("buyer").status_code, 403)
        self.assertFalse(AdminDevice.objects.exists())
        self.assertEqual(AdminLog.objects.filter(action="login_failed", ok=False).count(), 3)
        # Введённое имя неудачного входа (там бывает пароль) в журнал не попадает
        self.assertFalse(AdminLog.objects.filter(username="nobody").exists())

    def test_bad_login_requests(self):
        for body in ({}, {"username": "staff"}, {"username": ["a"], "password": "b"}, {"username": "a", "password": 1}):
            self.assertEqual(self.post("login", body).status_code, 400, body)

    def test_ip_limit(self):
        for _i in range(auth.LOGIN_LIMIT_IP):
            self.assertEqual(self.login(password="nope").status_code, 401)
        resp = self.login()  # верный пароль тоже не проверяется
        self.assertEqual((resp.status_code, resp.json()["error"]), (429, "too_many_attempts"))
        self.assertEqual(self.login(headers={}, HTTP_X_REAL_IP="10.0.0.9").status_code, 200)
        AdminLog.objects.update(created_at=timezone.now() - auth.LOGIN_WINDOW)
        self.assertEqual(self.login().status_code, 200)

    def test_user_limit_across_addresses(self):
        with mock.patch.object(auth, "LOGIN_LIMIT_USER", 3):
            for i in range(3):
                self.login(password="nope", HTTP_X_REAL_IP=f"10.0.0.{i}")
            self.assertEqual(self.login("STAFF", HTTP_X_REAL_IP="10.0.1.1").status_code, 429)
            self.assertEqual(self.login("boss", HTTP_X_REAL_IP="10.0.1.1").status_code, 200)

    def test_successful_logins_are_not_limited(self):
        for _i in range(auth.LOGIN_LIMIT_IP + 2):
            self.assertEqual(self.login().status_code, 200)


class TokenTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.sign_in()

    def assertRejected(self, status=401):
        self.assertEqual(self.get("me").status_code, status)

    def test_every_address_requires_token(self):
        from .urls import urlpatterns

        for pattern in urlpatterns:
            if pattern.name == "login":
                continue
            values = {"int": 1, "slug": "home", "uuid": "0" * 8 + "-0000-0000-0000-" + "0" * 12}
            args = [v for kind, v in values.items() if f"<{kind}:" in str(pattern.pattern)]
            for method in ("GET", "POST"):
                resp = self.call(method, pattern.name, {}, *args, token="")
                self.assertIn(resp.status_code, (401, 405), pattern.name)
            self.assertIn(401, [self.call(m, pattern.name, {}, *args, token="tva_bad").status_code
                                for m in ("GET", "POST")], pattern.name)

    def test_site_session_is_not_enough(self):
        self.client.force_login(self.boss)
        self.assertEqual(self.get("overview", token="").status_code, 401)

    def test_logout_revokes(self):
        self.assertEqual(self.post("logout").status_code, 200)
        self.assertRejected()

    def test_password_change_revokes(self):
        self.staff.set_password("An0ther-pass!")
        self.staff.save()
        self.assertRejected()

    def test_inactive_user(self):
        User.objects.filter(pk=self.staff.pk).update(is_active=False)
        self.assertRejected()

    def test_role_change_applies_at_once(self):
        roles.set_role(self.staff, roles.PLAYERS)
        self.assertRejected(403)

    def test_idle_device(self):
        AdminDevice.objects.update(last_used_at=timezone.now() - datetime.timedelta(days=IDLE_DAYS, minutes=1))
        self.assertRejected()

    def test_https_only(self):
        resp = self.get("me", secure=False)
        self.assertNotEqual(resp.status_code, 200)
        with override_settings(SECURE_SSL_REDIRECT=False):
            self.assertEqual(self.get("me", secure=False).json()["error"], "https_required")
            with override_settings(DEBUG=True):
                self.assertEqual(self.get("me", secure=False).status_code, 200)

    def test_errors_are_json(self):
        self.assertEqual(self.post("order_status", {}, 999).json()["error"], "not_found")
        self.assertEqual(self.get("logout").json()["error"], "method_not_allowed")
        with mock.patch("adminapi.views.operations.overview_stats", side_effect=RuntimeError("secret")):
            resp = self.get("overview")
        self.assertEqual(resp.status_code, 500)
        self.assertNotIn("secret", resp.content.decode())
        url = reverse("adminapi:logout")
        headers = {"Authorization": f"Bearer {self.token}"}
        self.assertEqual(self.client.post(url, {"a": 1}, secure=True, headers=headers).status_code, 415)
        self.assertEqual(self.client.post(url, "[1]", content_type="application/json", secure=True,
                                          headers=headers).status_code, 400)

    def test_language(self):
        resp = self.get("logout", headers={"Authorization": f"Bearer {self.token}", "Accept-Language": "en"})
        self.assertEqual(resp.json()["message"], "Method not supported.")


class PanelDevicesTests(ApiTestCase):
    url = "/ru/manage/devices/"

    def test_revoke_from_panel(self):
        self.sign_in()
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(self.url), "PC-1")
        self.client.post(self.url, {"device": AdminDevice.objects.get().pk})
        self.assertEqual(self.get("me").status_code, 401)
        self.assertTrue(AdminLog.objects.filter(action="device_revoked").exists())
        self.assertNotContains(self.client.get(self.url), "Отключить это устройство?")

    def test_staff_sees_only_own_devices(self):
        self.sign_in("boss")
        device = AdminDevice.objects.get()
        self.client.force_login(self.staff)
        self.assertNotContains(self.client.get(self.url), "PC-1")
        self.assertEqual(self.client.post(self.url, {"device": device.pk}).status_code, 404)
        self.assertEqual(self.get("me").status_code, 200)
        self.client.force_login(self.boss)
        self.assertContains(self.client.get(self.url), "PC-1")

    def test_buyer_has_no_access(self):
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(self.url).status_code, 403)


class OrderApiTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.sign_in()

    def set_status(self, order, new, expected=None):
        return self.post("order_status", {"status": new, "expected_status": expected or order.status}, order.pk)

    def test_list_filters(self):
        first, second = self.order(), self.order(status="paid", provider_payment_id="txn_zzz")
        self.assertEqual(self.get("orders").json()["total"], 2)
        found = self.get("orders", {"status": "paid"}).json()["items"]
        self.assertEqual([o["id"] for o in found], [second.pk])
        self.assertEqual((found[0]["amount"], found[0]["can_refund"]), ("10.00", True))
        self.assertEqual([o["id"] for o in self.get("orders", {"q": "ZZZ"}).json()["items"]], [second.pk])
        self.assertIn(first.pk, [o["id"] for o in self.get("orders", {"q": f"#{first.pk}"}).json()["items"]])
        self.assertEqual(self.get("orders", {"q": "9" * 30}).json()["total"], 0)

    def test_status_opens_and_closes_access(self):
        order = self.order()
        data = self.set_status(order, "paid").json()
        self.assertEqual((data["order"]["status"], data["messages"][0]["level"]), ("paid", "success"))
        self.assertTrue(License.objects.get(order=order).is_active)
        self.set_status(order, "review", "paid")
        self.assertFalse(License.objects.get(order=order).is_active)
        entry = AdminLog.objects.first()
        self.assertEqual((entry.action, entry.target, entry.details, entry.username, entry.device_name),
                         ("order_status", f"#{order.pk}", "paid → review", "staff", "PC-1"))

    def test_only_manual_statuses(self):
        order = self.order()
        self.assertEqual(self.set_status(order, "refunded").status_code, 409)
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")

    def test_stale_order_is_not_changed(self):
        order = self.order(status="paid")
        for name in ("order_status", "order_refund"):
            resp = self.post(name, {"status": "review", "expected_status": "pending"}, order.pk)
            self.assertEqual((resp.status_code, resp.json()["error"]), (409, "stale"))
            self.assertEqual(resp.json()["order"]["status"], "paid")
            self.assertEqual(self.post(name, {"status": "review"}, order.pk).status_code, 409)

    @override_settings(DEBUG=True)  # демо-оплата работает только в разработке
    def test_refund_is_final(self):
        order = self.order(status="paid")
        resp = self.post("order_refund", {"expected_status": "paid", "reason": "просьба"}, order.pk)
        self.assertEqual(resp.json()["order"]["status"], "refunded")
        self.assertFalse(License.objects.get(order=order).is_active)
        self.assertEqual(self.set_status(order, "paid", "refunded").status_code, 409)
        self.assertEqual(self.post("order_refund", {"expected_status": "refunded"}, order.pk).status_code, 409)
        self.assertIn("просьба", AdminLog.objects.filter(action="order_refund").get().details)

    @override_settings(DEBUG=True)  # демо-оплата работает только в разработке
    def test_refund_rejected_by_provider(self):
        order = self.order(status="paid")
        with mock.patch("payments.providers.DemoProvider.refund", side_effect=RuntimeError("declined")):
            resp = self.post("order_refund", {"expected_status": "paid"}, order.pk)
        self.assertEqual(resp.status_code, 409)
        self.assertIn("declined", resp.json()["message"])
        order.refresh_from_db()
        self.assertEqual(order.status, "paid")
        self.assertFalse(AdminLog.objects.get(action="order_refund").ok)

    def _invoice(self):
        order = self.order(provider="invoice", provider_payment_id="")
        Invoice.objects.create(order=order, company_name="ACME", address="a", country="UA", email="acme@example.com",
                               due_date=timezone.localdate())
        return order

    def test_invoice(self):
        order = self._invoice()
        item = self.get("orders", {"provider": "invoice", "q": "acme"}).json()["items"][0]
        self.assertEqual((item["invoice"]["company"], item["invoice"]["can_edit"]), ("ACME", True))
        self.assertEqual(self.get("orders", {"q": item["invoice"]["number"]}).json()["total"], 1)
        act = lambda expected="pending", **kw: self.post("order_invoice", {"expected_status": expected, **kw}, order.pk)
        self.assertEqual(act(action="link", payoneer_link="javascript:1").status_code, 409)
        self.assertEqual(act(action="bad").status_code, 400)
        link = "https://link.payoneer.com/Token?t=1"
        self.assertEqual(act(action="link", payoneer_link=link).json()["order"]["invoice"]["payoneer_link"], link)
        self.assertIn(link, mail.outbox[-1].body)
        self.assertEqual(act(action="paid", payment_id="P-1").json()["order"]["payment_id"], "P-1")
        self.assertEqual(act("paid", action="cancel").status_code, 409)

    def test_invoice_cancel(self):
        order = self._invoice()
        resp = self.post("order_invoice", {"expected_status": "pending", "action": "cancel"}, order.pk)
        self.assertEqual(resp.json()["order"]["status"], "cancelled")

    def test_overview(self):
        self.order(status="paid", paid_at=timezone.now())
        self.order(status="paid", paid_at=timezone.now() - datetime.timedelta(days=10), amount=Decimal("5"))
        self.order(status="review")
        ContactMessage.objects.create(name="N", email="n@example.com", message="m")
        data = self.get("overview").json()
        self.assertEqual(data["stats"]["revenue"], [{"currency": "USD", "total": "15.00"}])
        self.assertEqual([p["sales"] for p in data["periods"]], [1, 1, 2])
        self.assertEqual(data["attention"], {"messages": 1, "review": 1, "invoices": 0})
        self.assertEqual(len(data["recent_orders"]), 3)


class LicenseAndMessageApiTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.sign_in()

    def test_licenses(self):
        lic = License.objects.create(user=self.buyer, product=self.product, max_devices=1)
        LicenseActivation.objects.create(license=lic, device_id="d1")
        item = self.get("licenses", {"q": lic.key.lower()}).json()["items"][0]
        self.assertEqual((item["devices_used"], item["devices_max"], item["is_active"]), (1, 1, True))
        act = lambda action: self.post("license_action", {"action": action}, lic.pk)
        self.assertEqual(act("reset").json()["license"]["devices_used"], 0)
        self.assertTrue(act("revoke").json()["license"]["revoked"])
        self.assertEqual(self.get("licenses", {"state": "revoked"}).json()["total"], 1)
        self.assertFalse(act("restore").json()["license"]["revoked"])
        self.assertEqual(act("delete").status_code, 400)
        self.assertEqual(AdminLog.objects.filter(action="license").count(), 3)

    def test_messages(self):
        msg = ContactMessage.objects.create(name="N", email="n@example.com", message="текст", topic="bug")
        self.assertEqual(self.get("messages").json()["items"][0]["text"], "текст")
        update = lambda value: self.post("message_update", {"is_processed": value}, msg.pk)
        self.assertTrue(update(True).json()["message"]["is_processed"])
        self.assertTrue(update(True).json()["message"]["is_processed"])  # повтор не возвращает в работу
        self.assertEqual(self.get("messages").json()["total"], 0)
        self.assertEqual(self.get("messages", {"show": "all"}).json()["total"], 1)
        self.assertEqual(update("да").status_code, 400)


TMP = tempfile.mkdtemp(prefix="tv-adminapi-")
_KEY = Ed25519PrivateKey.generate()  # временная пара: ключ издателя в тестах не используется
KEY_PATH = os.path.join(TMP, "test-signing.pem")
with open(KEY_PATH, "wb") as fh:
    fh.write(_KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()))
PUBLIC_HEX = _KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
HW = "ab" * 32


@override_settings(DISKFORGE_LICENSE_PRIVATE_KEY=KEY_PATH, DISKFORGE_LICENSE_PUBLIC_KEY_HEX=PUBLIC_HEX)
class DiskForgeApiTests(ApiTestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP, ignore_errors=True)

    def setUp(self):
        super().setUp()
        edition = ProductEdition.objects.create(product=self.product, name="Personal", price=Decimal("65"),
                                                diskforge_edition="personal")
        self.site_order = self.order(edition=edition, edition_name="Personal", status="paid")
        self.record = LicenseOrder.objects.get()

    def grant(self, *names):
        self.staff.user_permissions.add(*Permission.objects.filter(codename__in=names))

    def issue(self, **data):
        return self.post("diskforge_issue", {"payment_verified": True, **data}, self.record.pk)

    def test_permissions(self):
        self.sign_in()
        self.assertEqual(self.get("diskforge_orders").status_code, 403)
        self.assertNotIn("diskforge", self.get("overview").json()["attention"])
        self.grant("view_licenseorder")
        self.assertEqual(self.get("diskforge_orders").json()["total"], 1)
        self.assertEqual(self.post("diskforge_edit", {"machine_id": HW}, self.record.pk).status_code, 403)
        self.assertEqual(self.issue().status_code, 403)
        self.grant("change_licenseorder", "verify_payment")
        self.assertEqual(self.post("diskforge_edit", {"machine_id": HW}, self.record.pk).status_code, 200)
        self.assertEqual(self.issue().status_code, 403)
        self.assertFalse(IssuedLicense.objects.exists())
        self.grant("issue_license")
        self.assertTrue(self.get("me").json()["permissions"]["diskforge_issue"])
        self.assertEqual(self.issue().status_code, 200)

    def test_issue(self):
        self.sign_in("boss")
        resp = self.issue()  # кода оборудования ещё нет
        self.assertEqual(resp.status_code, 409)
        self.assertIn("код оборудования", resp.json()["message"])
        self.assertEqual(self.post("diskforge_edit", {"machine_id": "xyz"}, self.record.pk).status_code, 400)
        edited = self.post("diskforge_edit", {"machine_id": HW.upper()}, self.record.pk).json()["record"]
        self.assertEqual((edited["machine_id"], edited["site_order"]["status"]), (HW, "paid"))
        self.assertEqual(self.issue(payment_verified=False).status_code, 400)
        self.assertFalse(IssuedLicense.objects.exists())
        resp = self.issue()
        issued = IssuedLicense.objects.get()
        self.assertEqual(resp.json()["record"]["issued"]["id"], str(issued.pk))
        self.assertEqual(issued.created_by, self.boss)
        self.assertNotIn(issued.license_text, resp.content.decode())
        self.assertTrue(any("DiskForge" in m.subject and m.attachments for m in mail.outbox))
        self.assertEqual(self.issue().json()["messages"][0]["level"], "info")
        self.assertEqual(IssuedLicense.objects.count(), 1)
        self.assertEqual(self.post("diskforge_edit", {"machine_id": "cd" * 32}, self.record.pk).status_code, 409)
        self.assertEqual(self.get("diskforge_orders", {"state": "pending"}).json()["total"], 0)
        self.assertEqual(self.get("diskforge_orders", {"state": "issued", "q": "buyer"}).json()["total"], 1)

    def form(self, method="get", data=None, **query):
        url = reverse("adminapi:section_form", args=["diskforge"], query=query or None)
        return getattr(self.client, method)(url, data, content_type="application/json", secure=True,
                                            headers={"Authorization": f"Bearer {self.token}"})

    def test_corporate_order_with_term_and_reissue(self):
        self.sign_in("boss")
        today = timezone.now().date()
        values = {"edition": "corporate", "customer": "Firm", "email": "it@firm.test", "customer_kind": "company",
                  "company": "Firm LLC", "corporate_machines": HW, "expires_on": str(today + datetime.timedelta(days=30)),
                  "payment_reference": "bank-1"}
        self.assertEqual(self.form("post", {"values": {**values, "corporate_machines": "bad"}}).json()["error"], "invalid")
        resp = self.form("post", {"values": values})
        self.assertEqual(resp.status_code, 200, resp.content)
        record = LicenseOrder.objects.get(pk=resp.json()["id"])
        self.assertTrue(record.external_order_id.startswith("manual-"))
        codes = f"{HW}\n{'cd' * 32}"
        self.assertEqual(self.post("diskforge_edit", {"corporate_machines": "zz"}, record.pk).status_code, 400)
        edited = self.post("diskforge_edit", {"corporate_machines": codes}, record.pk).json()["record"]
        self.assertEqual((edited["corporate_machines"], edited["computers_limit"]), (codes.split(), 64))
        self.assertEqual(edited["expires_on"], values["expires_on"])
        self.assertEqual(self.form("get", reissue=record.pk).status_code, 404)  # ещё не выдана
        self.assertEqual(self.post("diskforge_issue", {"payment_verified": True}, record.pk).status_code, 200)
        # Выданную не изменить, но можно оформить новую на её основе
        self.assertEqual(self.form("post", {"values": {"expires_on": ""}}, id=record.pk).status_code, 400)
        resp = self.form("post", {"values": {"expires_on": ""}}, reissue=record.pk)
        self.assertEqual(resp.status_code, 200, resp.content)
        new = LicenseOrder.objects.get(pk=resp.json()["id"])
        self.assertEqual((new.external_order_id, new.expires_on, new.corporate_machines),
                         (f"{record.external_order_id}-m1", None, codes))
        self.assertEqual(new.payment_status, "pending")

    def test_order_form_needs_rights(self):
        self.sign_in()
        self.assertEqual(self.form().status_code, 403)
        self.grant("view_licenseorder", "change_licenseorder")
        self.assertEqual(self.form(id=self.record.pk).status_code, 200)
        self.assertEqual(self.form().status_code, 403)  # создание — отдельное право
        self.assertFalse(self.get("me").json()["permissions"]["diskforge_add"])
        self.grant("add_licenseorder")
        self.assertEqual(self.form().status_code, 200)

    def test_key_problem_reveals_nothing(self):
        self.sign_in("boss")
        LicenseOrder.objects.update(machine_id=HW)
        missing = os.path.join(TMP, "no-such-key.pem")
        with override_settings(DISKFORGE_LICENSE_PRIVATE_KEY=missing):
            resp = self.issue()
        self.assertEqual(resp.status_code, 500)
        self.assertNotIn("no-such-key", resp.content.decode())
        self.assertNotIn("no-such-key", AdminLog.objects.get(action="diskforge_issue").details)
        self.record.refresh_from_db()
        self.assertEqual(self.record.payment_status, "pending")

    def test_no_secrets_in_responses(self):
        keys = PaddleKeys(mode="live")
        keys.api_key, keys.client_token, keys.webhook_secret = "pdl_live_SECRET1", "live_SECRET2", "pdl_ntfset_SECRET3"
        keys.save()
        self.sign_in("boss")
        for name in ("me", "overview", "orders", "licenses", "diskforge_orders", "messages"):
            body = self.get(name).content.decode()
            for secret in ("SECRET", "pdl_", "PRIVATE KEY", keys.api_key_enc, self.boss.password, "token_hash"):
                self.assertNotIn(secret, body, name)
