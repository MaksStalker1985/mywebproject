import shutil
import tempfile
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from accounts import roles
from catalog.models import Product

from .models import InvoiceSettings, Order

MEDIA = tempfile.mkdtemp(prefix="tv-methods-")


@override_settings(MEDIA_ROOT=MEDIA, DEBUG=True, PAYMENTS_PROVIDER="demo", PAYMENTS_CURRENCY="EUR")
class ProductPaymentMethodsTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.addCleanup(translation.activate, "ru")
        InvoiceSettings.objects.create(pk=1, enabled=True, payoneer_email="p@example.com")
        self.product = Product.objects.create(kind="software", slug="df", title="DiskForge", price=Decimal("65"),
                                              is_published=True)
        self.product.file.save("df-methods.zip", ContentFile(b"x"))
        self.user = User.objects.create_user("buyer", "b@example.com", "S3cure-pass!")
        self.url = "/ru/catalog/df/"

    def _set(self, **values):
        Product.objects.filter(pk=self.product.pk).update(**values)
        self.product.refresh_from_db()

    def test_defaults_card_and_invoice(self):
        page = self.client.get(self.url).content.decode()
        self.assertIn('value="card"', page)
        self.assertIn('value="invoice"', page)
        self.assertNotIn("topic=payment", page)

    def test_only_contact(self):
        self._set(pay_card=False, pay_invoice=False, pay_contact=True)
        page = self.client.get(self.url).content.decode()
        self.assertIn('data-open-dialog="pay-dialog"', page)
        self.assertNotIn("guest-buy", page)
        self.assertIn(f"/ru/contact/?product={self.product.pk}&amp;topic=payment", page)
        contact = self.client.get(f"/ru/contact/?product={self.product.pk}&topic=payment").content.decode()
        self.assertIn('value="payment" selected', contact)
        # Карта и счёт закрыты и на сервере
        self.client.force_login(self.user)
        resp = self.client.post(reverse("payments:checkout", args=["df"]))
        self.assertIn("topic=payment", resp.url)
        self.assertEqual(self.client.get(reverse("payments:invoice_request", args=["df"])).status_code, 404)
        self.assertFalse(Order.objects.exists())

    def test_card_off_invoice_on(self):
        self._set(pay_card=False)
        page = self.client.get(self.url).content.decode()
        self.assertNotIn('value="card"', page)
        self.assertIn('value="invoice"', page)
        self.client.force_login(self.user)
        self.assertRedirects(self.client.post(reverse("payments:checkout", args=["df"])),
                             reverse("payments:invoice_request", args=["df"]))

    def test_all_off_no_buy_button(self):
        self._set(pay_card=False, pay_invoice=False)
        self.assertNotIn('data-open-dialog="pay-dialog"', self.client.get(self.url).content.decode())

    def test_guest_cannot_use_disabled_method(self):
        self._set(pay_invoice=False)
        self.client.post(reverse("payments:guest_checkout", args=["df"]),
                         {"email": "new@example.com", "accept_terms": "on", "method": "invoice"})
        self.assertFalse(User.objects.filter(email="new@example.com").exists())

    def test_dashboard_matrix(self):
        admin = User.objects.create_user("boss", password="S3cure-pass!")
        roles.set_role(admin, roles.ADMINS)
        self.client.force_login(admin)
        url = reverse("dashboard:payment_methods")
        self.assertContains(self.client.get(url), f'name="pay_card_{self.product.pk}"')
        resp = self.client.post(url, {"product_methods": "1", f"pay_invoice_{self.product.pk}": "on",
                                      f"pay_contact_{self.product.pk}": "on"}, follow=True)
        self.assertContains(resp, "изменено: 1")
        self.product.refresh_from_db()
        self.assertEqual((self.product.pay_card, self.product.pay_invoice, self.product.pay_contact), (False, True, True))
        resp = self.client.post(url, {"product_methods": "1"}, follow=True)
        self.assertContains(resp, "выключены все способы оплаты")
