import shutil
import tempfile
from decimal import Decimal

from django.contrib.auth.models import User
from django.core import mail
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from catalog.models import Product

from django.core.cache import cache

from .models import Invoice, InvoiceSettings, Order, PaymentSettings

MEDIA = tempfile.mkdtemp()


@override_settings(MEDIA_ROOT=MEDIA, DEBUG=True, PAYMENTS_CURRENCY="USD", PAYMENTS_PROVIDER="demo", CONTACT_EMAIL="support@example.com", NOTIFY_EMAIL="info@example.com",
                   EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class InvoiceTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        # Запросы к /en/ и /uk/ оставляют язык активным — возвращаем русский для следующих тестов
        self.addCleanup(translation.activate, "ru")
        self.user = User.objects.create_user("buyer", "b@example.com", "S3cure-pass!")
        self.other = User.objects.create_user("other", "o@example.com", "S3cure-pass!")
        self.staff = User.objects.create_user("staff", "s@example.com", "S3cure-pass!", is_staff=True)
        self.product = Product.objects.create(kind="software", slug="tool", title="Tool", short_description="s",
                                              description="d", price=Decimal("250.00"))
        self.product.file.save("tool.zip", ContentFile(b"bin"))
        seller = InvoiceSettings.load()
        seller.enabled = True
        seller.bank_details = "Bank: Test Bank\nIBAN: DE00 0000"
        seller.save()
        self.url = reverse("payments:invoice_request", args=["tool"])
        self.data = {"company_name": "ACME LLC", "tax_id": "12345678", "country": "Ukraine",
                     "address": "Kyiv, Main st. 1", "email": "billing@acme.test", "comment": ""}

    def _request(self, lang="en"):
        self.client.force_login(self.user)
        return self.client.post(f"/{lang}" + self.url[3:], self.data)

    def test_button_only_when_enabled(self):
        self.client.force_login(self.user)
        self.assertContains(self.client.get(self.product.get_absolute_url()), self.url)
        InvoiceSettings.objects.filter(pk=1).update(enabled=False)
        self.assertNotContains(self.client.get(self.product.get_absolute_url()), self.url)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_request_creates_pending_order_and_sends_mail(self):
        resp = self._request("en")
        invoice = Invoice.objects.get()
        order = invoice.order
        self.assertRedirects(resp, f"/en/payments/orders/{order.pk}/invoice/")
        self.assertEqual((order.provider, order.status, order.amount, order.currency),
                         ("invoice", Order.Status.PENDING, Decimal("250.00"), "USD"))
        self.assertEqual(invoice.language, "en")
        self.assertTrue(invoice.number.startswith("TV-"))
        to = sorted(m.to[0] for m in mail.outbox)
        self.assertEqual(to, ["billing@acme.test", "info@example.com"])
        client_mail = next(m for m in mail.outbox if m.to == ["billing@acme.test"])
        self.assertIn(invoice.number, client_mail.subject)
        self.assertIn("/en/payments/orders/", client_mail.body)
        self.assertTrue(client_mail.subject.startswith("Invoice "))
        self.assertIn("You requested invoice", client_mail.body)
        self.assertContains(self.client.get(f"/en/payments/orders/{order.pk}/invoice/"), "Total due")
        # Пока счёт не оплачен — скачать нельзя
        self.assertRedirects(self.client.get(reverse("catalog:download", args=["tool"])),
                             self.product.get_absolute_url())

    def test_invoice_page_shows_details_and_is_private(self):
        self._request("ru")
        order = Order.objects.get()
        page = self.client.get(reverse("payments:invoice", args=[order.pk]))
        self.assertContains(page, "ACME LLC")
        self.assertContains(page, "IBAN: DE00 0000")
        self.assertContains(page, order.invoice.number)
        # Старая страница результата ведёт на счёт
        self.assertRedirects(self.client.get(order.get_absolute_url()), reverse("payments:invoice", args=[order.pk]))
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("payments:invoice", args=[order.pk])).status_code, 404)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse("payments:invoice", args=[order.pk])).status_code, 200)

    def test_second_request_reuses_pending_invoice(self):
        self._request()
        resp = self.client.get(self.url)
        self.assertRedirects(resp, reverse("payments:invoice", args=[Order.objects.get().pk]))
        self.assertEqual(Order.objects.count(), 1)

    def test_admin_sends_link_and_marks_paid(self):
        self._request("uk")
        order = Order.objects.get()
        mail.outbox.clear()
        self.client.force_login(self.staff)
        action = reverse("dashboard:order_invoice", args=[order.pk])
        self.client.post(action, {"action": "link", "payoneer_link": "https://link.payoneer.com/Token?t=abc"})
        order.invoice.refresh_from_db()
        self.assertEqual(order.invoice.payoneer_link, "https://link.payoneer.com/Token?t=abc")
        self.assertEqual(mail.outbox[-1].to, ["billing@acme.test"])
        self.assertIn("link.payoneer.com", mail.outbox[-1].body)

        self.client.post(action, {"action": "paid", "payment_id": "PNR-1"})
        order.refresh_from_db()
        self.assertEqual((order.status, order.provider_payment_id), (Order.Status.PAID, "PNR-1"))
        self.assertIn("/uk/", mail.outbox[-1].body)
        self.assertIn("Оплату за рахунком", mail.outbox[-1].body)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("catalog:download", args=["tool"])).status_code, 200)

    def test_customer_cannot_mark_paid_and_can_cancel(self):
        self._request()
        order = Order.objects.get()
        resp = self.client.post(reverse("dashboard:order_invoice", args=[order.pk]), {"action": "paid"})
        self.assertIn(resp.status_code, {302, 403})
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PENDING)
        self.client.post(reverse("payments:invoice_cancel", args=[order.pk]))
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)

    def test_refund_of_invoice_order_is_manual(self):
        self._request()
        order = Order.objects.get()
        order.mark_paid("PNR-2")
        self.client.force_login(self.staff)
        self.client.post(reverse("dashboard:order_refund", args=[order.pk]))
        order.refresh_from_db()
        self.assertEqual((order.status, order.refund_id), (Order.Status.REFUNDED, f"manual-{order.pk}"))

    def test_settings_require_payment_method(self):
        self.client.force_login(self.staff)
        url = reverse("dashboard:invoice_settings")
        self.assertEqual(self.client.get(url).status_code, 200)
        resp = self.client.post(url, {"enabled": "on", "seller_name": "S", "seller_address": "A",
                                      "seller_email": "office@example.com", "due_days": 10})
        self.assertEqual(resp.status_code, 200)  # форма с ошибкой: нет реквизитов
        self.client.post(url, {"enabled": "on", "seller_name": "S", "seller_address": "A",
                               "seller_email": "office@example.com", "payoneer_email": "pay@example.com",
                               "due_days": 10})
        self.assertEqual(InvoiceSettings.load().payoneer_email, "pay@example.com")

    def test_bank_details_match_invoice_currency(self):
        InvoiceSettings.objects.filter(pk=1).update(bank_details_usd="USD ACCOUNT 111", bank_details_eur="EUR IBAN 222")
        self._request()
        page = self.client.get(reverse("payments:invoice", args=[Order.objects.get().pk]))
        self.assertContains(page, "USD ACCOUNT 111")
        self.assertNotContains(page, "EUR IBAN 222")
        self.assertNotContains(page, "IBAN: DE00")  # общие реквизиты не нужны, есть USD


@override_settings(PAYMENTS_CURRENCY="UAH")
class CurrencySettingsTests(TestCase):
    def setUp(self):
        self.addCleanup(cache.clear)
        self.staff = User.objects.create_user("staff", "s@example.com", "S3cure-pass!", is_staff=True)
        self.user = User.objects.create_user("u", "u@example.com", "S3cure-pass!")
        self.product = Product.objects.create(kind="software", slug="p", title="P", short_description="s",
                                              description="d", price=Decimal("100"), is_published=True)

    def test_default_comes_from_env(self):
        self.assertEqual(self.product.currency, "UAH")

    def test_admin_changes_currency(self):
        url = reverse("dashboard:payment_methods")
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.post(url, {"currency": "EUR", "card_enabled": "on"})
        self.assertEqual(PaymentSettings.load().currency, "EUR")
        self.assertEqual(Product.objects.get(pk=self.product.pk).currency, "EUR")
        self.assertContains(self.client.get(self.product.get_absolute_url()), "100 EUR")
        self.client.post(url, {"currency": "XXX", "card_enabled": "on"})
        self.assertEqual(PaymentSettings.load().currency, "EUR")


@override_settings(PAYMENTS_PROVIDER="paddle", PADDLE_API_KEY="", PADDLE_CLIENT_TOKEN="", PAYMENTS_CURRENCY="USD",
                   DEBUG=False)
class UnconfiguredCardPaymentsTests(TestCase):
    """На сервере PAYMENTS_PROVIDER=paddle без ключей: вместо ошибки 500 — покупка по счёту."""

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("buyer", "b@example.com", "S3cure-pass!")
        self.product = Product.objects.create(kind="software", slug="tool", title="Tool", short_description="s",
                                              description="d", price=Decimal("100"))
        self.product.file.save("tool-unconf.zip", ContentFile(b"bin"))
        self.addCleanup(self.product.file.delete, save=False)
        self.client.force_login(self.user)

    def _enable_invoices(self):
        s = InvoiceSettings.load()
        s.enabled, s.bank_details_usd = True, "Bank: X"
        s.save()

    def test_checkout_redirects_to_invoice(self):
        self._enable_invoices()
        resp = self.client.post(reverse("payments:checkout", args=["tool"]))
        self.assertRedirects(resp, reverse("payments:invoice_request", args=["tool"]))
        self.assertFalse(Order.objects.exists())
        page = self.client.get(self.product.get_absolute_url())
        self.assertNotContains(page, reverse("payments:checkout", args=["tool"]))
        self.assertContains(page, reverse("payments:invoice_request", args=["tool"]))

    def test_no_payment_method_shows_message(self):
        resp = self.client.post(reverse("payments:checkout", args=["tool"]))
        self.assertRedirects(resp, self.product.get_absolute_url(), fetch_redirect_response=False)
        page = self.client.get(self.product.get_absolute_url())
        self.assertNotContains(page, reverse("payments:checkout", args=["tool"]))


@override_settings(DEBUG=True, PAYMENTS_PROVIDER="demo", PAYMENTS_CURRENCY="USD")
class PaymentMethodsTests(TestCase):
    """Панель → Способы оплаты: администратор включает карту и счета; окно «Оплатить» показывает включённые."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.staff = User.objects.create_user("staff", "s@example.com", "S3cure-pass!", is_staff=True)
        self.user = User.objects.create_user("u", "u@example.com", "S3cure-pass!")
        self.product = Product.objects.create(kind="software", slug="m", title="M", short_description="s",
                                              description="d", price=Decimal("100"))
        self.product.file.save("m-methods.zip", ContentFile(b"bin"))
        self.addCleanup(self.product.file.delete, save=False)
        self.url = reverse("dashboard:payment_methods")
        self.checkout = reverse("payments:checkout", args=["m"])
        self.invoice = reverse("payments:invoice_request", args=["m"])

    def _page(self):
        self.client.force_login(self.user)
        return self.client.get(self.product.get_absolute_url())

    def test_toggle_methods(self):
        self.client.force_login(self.staff)
        page = self.client.get(self.url)
        self.assertContains(page, 'name="card_enabled"')
        # Без реквизитов счета не включить
        resp = self.client.post(self.url, {"currency": "USD", "card_enabled": "on", "invoice_enabled": "on"})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(InvoiceSettings.load().enabled)

        InvoiceSettings.objects.update_or_create(pk=1, defaults={"bank_details_usd": "Bank: X"})
        self.client.post(self.url, {"currency": "USD", "card_enabled": "on", "invoice_enabled": "on"})
        self.assertTrue(InvoiceSettings.load().enabled)
        page = self._page()
        self.assertContains(page, 'id="pay-dialog"')
        self.assertContains(page, self.checkout)
        self.assertContains(page, self.invoice)

        # Карта выключена — в окне только счёт, прямой POST на оплату картой уводит к счёту
        self.client.force_login(self.staff)
        self.client.post(self.url, {"currency": "USD", "invoice_enabled": "on"})
        self.assertFalse(PaymentSettings.load().card_enabled)
        page = self._page()
        self.assertNotContains(page, self.checkout)
        self.assertContains(page, self.invoice)
        self.assertRedirects(self.client.post(self.checkout), self.invoice)

        # Всё выключено — окна нет
        self.client.force_login(self.staff)
        self.client.post(self.url, {"currency": "USD"})
        page = self._page()
        self.assertNotContains(page, 'id="pay-dialog"')
        self.assertContains(page, "Покупка временно недоступна")
