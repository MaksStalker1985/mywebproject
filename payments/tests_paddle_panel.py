"""Подключение Paddle из Панели: хранение ключей, проверка, уведомления, режимы и доступ."""
import hashlib
import hmac
import json
import time
from decimal import Decimal
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts import roles
from catalog.models import Product
from payments import paddle
from payments.models import Order, PaddleKeys, PaymentSettings
from payments.providers import PaddleError, card_checkout_available, card_provider_name

ORIGINAL_SECRET = settings.SECRET_KEY
API = "payments.providers.PaddleProvider._api"
KEY, TOKEN, SECRET = "pdl_sdbx_apikey_SECRETKEY1", "test_TOKENVALUE2", "pdl_ntfset_HOOKSECRET3"
LIVE_KEY, LIVE_TOKEN = "pdl_live_apikey_LIVEKEY4", "live_LIVETOKEN5"


@override_settings(PAYMENTS_PROVIDER="paddle", PADDLE_API_KEY="", PADDLE_CLIENT_TOKEN="", PADDLE_WEBHOOK_SECRET="",
                   PAYMENTS_CURRENCY="USD", SITE_URL="https://shop.example")
class PaddlePanelTests(TestCase):
    def setUp(self):
        cache.clear()
        self.root = User.objects.create_superuser("root", "r@example.com", "S3cure-pass!")
        self.url = reverse("dashboard:paddle_settings")
        self.client.force_login(self.root)

    def _post(self, action, mode="sandbox", **values):
        return self.client.post(self.url, {"action": action, "mode": mode,
                                           **{f"{mode}-{k}": v for k, v in values.items()}}, follow=True)

    def _connect(self, mode="sandbox", key=KEY, token=TOKEN, enable=True):
        with mock.patch(API, return_value=[]):
            self._post("save", mode, api_key=key, client_token=token)
        with mock.patch(API, side_effect=[[], {"id": "n1", "endpoint_secret_key": SECRET}]) as api:
            self._post("webhook", mode)
        if enable:
            self._post("enable", mode)
        return api

    def test_only_superuser(self):
        admin = User.objects.create_user("boss", "boss@example.com", "S3cure-pass!")
        roles.set_role(admin, roles.ADMINS)
        self.client.force_login(admin)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, {"action": "save", "mode": "live"}).status_code, 403)
        self.assertNotContains(self.client.get(reverse("dashboard:payment_methods")), self.url)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_connect_and_enable(self):
        api = self._connect()
        method, path, payload = api.call_args.args
        self.assertEqual((method, path), ("POST", "/notification-settings"))
        self.assertEqual(payload["destination"], "https://shop.example/payments/webhook/paddle/")
        self.assertEqual(PaymentSettings.load().paddle_mode, "sandbox")
        cfg = paddle.active_config()
        self.assertEqual((cfg.api_key, cfg.client_token, cfg.webhook_secret, cfg.sandbox), (KEY, TOKEN, SECRET, True))

    def test_keys_encrypted_and_never_shown(self):
        self._connect()
        with connection.cursor() as cur:
            cur.execute("SELECT * FROM payments_paddlekeys")
            raw = repr(cur.fetchall())
        page = self.client.get(self.url).content.decode()
        for value in (KEY, TOKEN, SECRET):
            self.assertNotIn(value, raw)
            self.assertNotIn(value, page)
            self.assertNotIn(value, repr(paddle.active_config()))
        self.assertIn("…KEY1", page)
        # Отклонённая форма тоже не возвращает введённое
        resp = self._post("save", "live", api_key=KEY)
        self.assertEqual(resp.status_code, 400)
        self.assertNotContains(resp, KEY, status_code=400)

    def test_secret_key_change(self):
        self._connect()
        with override_settings(SECRET_KEY="another-secret"):
            self.assertEqual(paddle.active_config().api_key, "")
            self.assertFalse(card_checkout_available(self.root))
        with override_settings(SECRET_KEY="another-secret", SECRET_KEY_FALLBACKS=[ORIGINAL_SECRET]):
            self.assertEqual(paddle.active_config().api_key, KEY)

    def test_rejected_key_does_not_replace_working_one(self):
        self._connect()
        with mock.patch(API, side_effect=PaddleError(403, "forbidden", "no")):
            resp = self._post("save", api_key="pdl_sdbx_apikey_BAD")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(paddle.active_config().api_key, KEY)

    def test_network_error_saves_with_warning(self):
        with mock.patch(API, side_effect=OSError("down")):
            resp = self._post("save", api_key=KEY)
        self.assertContains(resp, "не проверен")
        self.assertEqual(PaddleKeys.objects.get().api_key, KEY)

    def test_empty_fields_keep_values(self):
        self._connect()
        self._post("save", client_token="test_NEW")
        cfg = paddle.active_config()
        self.assertEqual((cfg.api_key, cfg.client_token, cfg.webhook_secret), (KEY, "test_NEW", SECRET))

    def test_wrong_values(self):
        for mode, values in (("live", {"api_key": KEY}), ("sandbox", {"api_key": LIVE_KEY}),
                             ("live", {"client_token": TOKEN}), ("sandbox", {"client_token": KEY}),
                             ("sandbox", {"api_key": TOKEN}), ("sandbox", {"api_key": "pdl a"})):
            with self.subTest(mode=mode, values=values), mock.patch(API, return_value=[]):
                self.assertEqual(self._post("save", mode, **values).status_code, 400)
        self.assertFalse(PaddleKeys.objects.exists())
        self.assertEqual(self.client.post(self.url, {"action": "save", "mode": "x"}).status_code, 400)

    def test_enable_needs_everything(self):
        with mock.patch(API, return_value=[]):
            self._post("save", "live", api_key=LIVE_KEY, client_token=LIVE_TOKEN)
        self._post("enable", "live")
        self.assertEqual(PaymentSettings.load().paddle_mode, "")

    def test_existing_webhook_reused(self):
        self._connect()
        dest = {"id": "ntfset_9", "destination": paddle.webhook_url(), "active": False, "subscribed_events": []}
        with mock.patch(API, side_effect=[[dest], {**dest, "endpoint_secret_key": "pdl_ntfset_new"}]) as api:
            self._post("webhook")
        self.assertEqual(api.call_args.args[:2], ("PATCH", "/notification-settings/ntfset_9"))
        self.assertEqual(paddle.active_config().webhook_secret, "pdl_ntfset_new")

    def test_check_reports_mismatch(self):
        self._connect()
        dest = {"id": "n", "destination": paddle.webhook_url(), "active": True, "endpoint_secret_key": "other",
                "subscribed_events": [{"name": e} for e in ["transaction.paid"]]}
        with mock.patch(API, return_value=[dest]):
            resp = self._post("check")
        self.assertContains(resp, "не совпадает")
        self.assertContains(resp, "adjustment.updated")

    def test_disable_and_delete(self):
        self._connect()
        self._post("delete")
        self.assertTrue(PaddleKeys.objects.exists())  # работающий режим не удаляется
        self._post("disable")
        self.assertEqual(PaymentSettings.load().paddle_mode, "")
        self._post("delete")
        self.assertFalse(PaddleKeys.objects.exists())

    def test_saving_methods_form_keeps_mode(self):
        self._connect()
        self.client.post(reverse("dashboard:payment_methods"), {"currency": "USD", "card_enabled": "on"})
        self.assertEqual(PaymentSettings.load().paddle_mode, "sandbox")

    def test_panel_wins_over_other_provider(self):
        with override_settings(PAYMENTS_PROVIDER="stripe"):
            self._connect()
            self.assertEqual(card_provider_name(), "paddle")

    def _product(self):
        product = Product.objects.create(kind="software", slug="tool", title="Tool", short_description="s",
                                         description="d", price=Decimal("10"))
        product.file.save("tool-paddle-panel.zip", ContentFile(b"bin"))
        self.addCleanup(product.file.delete, save=False)
        return product

    def test_sandbox_hidden_from_buyers_live_visible(self):
        self._connect()
        product = self._product()
        buyer = User.objects.create_user("u", "u@example.com", "S3cure-pass!")
        checkout = reverse("payments:checkout", args=["tool"])
        self.assertTrue(product.payment_options(self.root)["card"])
        self.client.force_login(buyer)
        with mock.patch(API) as api:
            self.client.post(checkout)
            self.client.logout()
            self.client.post(reverse("payments:guest_checkout", args=["tool"]),
                             {"email": "g@example.com", "accept_terms": "on", "method": "card"})
        api.assert_not_called()
        self.assertFalse(Order.objects.exists())

        self.client.force_login(self.root)
        self._connect("live", LIVE_KEY, LIVE_TOKEN)
        self.client.force_login(buyer)
        with mock.patch(API, return_value={"id": "txn_1"}):
            resp = self.client.post(checkout, follow=True)
        self.assertContains(resp, LIVE_TOKEN)
        self.assertNotContains(resp, LIVE_KEY)

    def test_webhook_uses_panel_secret(self):
        self._connect()
        raw, ts = json.dumps({"event_type": "x"}).encode(), str(int(time.time()))

        def send(secret):
            h1 = hmac.new(secret.encode(), f"{ts}:".encode() + raw, hashlib.sha256).hexdigest()
            return self.client.post(reverse("paddle_webhook"), raw, content_type="application/json",
                                    HTTP_PADDLE_SIGNATURE=f"ts={ts};h1={h1}").status_code
        self.assertEqual(send(SECRET), 200)
        self.assertEqual(send(""), 400)
        self._post("disable")
        self.assertEqual(send(""), 400)  # секрета нет — подпись пустым ключом не принимается
