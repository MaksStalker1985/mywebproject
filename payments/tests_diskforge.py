"""Лицензии DiskForge: заказ сайта → заказ DiskForge → выдача администратором → письмо и кабинет.
Ключ — временная пара, созданная в тесте; ключ издателя не используется."""
import os
import shutil
import tempfile
from decimal import Decimal

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from catalog.models import Product, ProductEdition
from diskforge_licensing.models import IssuedLicense, LicenseOrder
from diskforge_licensing.services import confirm_payment_and_issue
from diskforge_licensing.signing import activation_code

from .models import License, Order

TMP = tempfile.mkdtemp(prefix="tv-df-")
_KEY = Ed25519PrivateKey.generate()
KEY_PATH = os.path.join(TMP, "test-signing.pem")
with open(KEY_PATH, "wb") as fh:
    fh.write(_KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()))
PUBLIC_HEX = _KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
HW = "ab" * 32


@override_settings(MEDIA_ROOT=os.path.join(TMP, "media"), DEBUG=True, PAYMENTS_PROVIDER="demo",
                   PAYMENTS_CURRENCY="USD", DISKFORGE_LICENSE_PRIVATE_KEY=KEY_PATH,
                   DISKFORGE_LICENSE_PUBLIC_KEY_HEX=PUBLIC_HEX)
class DiskForgeFlowTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP, ignore_errors=True)

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("buyer", "buyer@example.com", "S3cure-pass!", first_name="Ivan")
        self.admin = User.objects.create_superuser("admin", "a@example.com", "S3cure-pass!")
        self.product = Product.objects.create(kind="software", slug="diskforge", title="DiskForge",
                                              price=Decimal("65"), is_published=True)
        self.product.file.name = "downloads/df.bin"
        self.product.save()
        self.personal = ProductEdition.objects.create(product=self.product, name="Personal", price=Decimal("65"),
                                                      is_default=True, diskforge_edition="personal")
        self.tech = ProductEdition.objects.create(product=self.product, name="Technician", price=Decimal("249"),
                                                  diskforge_edition="technician", diskforge_lifetime=True)

    def _pay(self, edition, **post):
        self.client.force_login(self.user)
        self.client.post(reverse("payments:checkout", args=["diskforge"]), {"edition": edition.pk, **post})
        order = Order.objects.filter(user=self.user).latest("pk")
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("payments:demo_checkout", args=[order.pk]), {"action": "pay"})
        order.refresh_from_db()
        return order, License.objects.get(order=order)

    def test_paid_order_creates_pending_diskforge_order_with_checkout_code(self):
        page = self.client.get("/ru/catalog/diskforge/")
        self.assertContains(page, 'name="hardware_code"')
        order, lic = self._pay(self.personal, hardware_code=HW.upper())
        record = LicenseOrder.objects.get(external_order_id=f"tv-license-{lic.pk}")
        self.assertEqual((record.edition, record.machine_id, record.email, record.payment_status),
                         ("personal", HW, "buyer@example.com", "pending"))
        self.assertFalse(IssuedLicense.objects.exists())  # сайт сам не выдаёт
        receipt = mail.outbox[-1].body
        self.assertIn("пришлём отдельным письмом", receipt)
        self.assertNotIn(lic.key, receipt)
        cabinet = self.client.get(reverse("accounts:cabinet")).content.decode()
        self.assertIn("готовится", cabinet)
        # Повторное сохранение заказа не создаёт второй заказ DiskForge
        order.save()
        self.assertEqual(LicenseOrder.objects.count(), 1)

    def test_code_in_cabinet_then_admin_issues_and_buyer_gets_email_and_file(self):
        _order, lic = self._pay(self.personal)
        record = LicenseOrder.objects.get()
        self.assertEqual(record.machine_id, "")
        self.assertIn("Для лицензии Personal нужен код оборудования", mail.outbox[-1].body)
        url = reverse("payments:diskforge_hardware", args=[lic.pk])
        self.client.post(url, {"hardware_code": "bad"})
        record.refresh_from_db()
        self.assertEqual(record.machine_id, "")
        self.client.post(url, {"hardware_code": " " + HW + " "})
        record.refresh_from_db()
        self.assertEqual(record.machine_id, HW)
        # Чужой не может
        other = User.objects.create_user("other", "o@example.com", "S3cure-pass!")
        self.client.force_login(other)
        self.assertEqual(self.client.post(url, {"hardware_code": HW}).status_code, 404)
        # Администратор подтверждает
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            issued, created = confirm_payment_and_issue(record.pk, actor=self.admin)
        self.assertTrue(created)
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertEqual(msg.to, ["buyer@example.com"])
        self.assertIn(activation_code(issued.license_text), msg.body)
        name, content, _mime = msg.attachments[0]
        self.assertTrue(name.endswith(".license"))
        self.assertEqual(content, issued.license_text.encode("ascii"))
        self.assertTrue(content.startswith(b"DFLICENSE1\n"))
        self.assertNotIn(b"\r\n", content)
        # Кабинет: скачивание, код больше менять нельзя
        self.client.force_login(self.user)
        resp = self.client.get(reverse("payments:diskforge_file", args=[lic.pk, "license"]))
        self.assertEqual(resp.content, issued.license_text.encode("ascii"))
        self.assertContains(self.client.get(reverse("accounts:cabinet")), "Файл .license")
        self.client.post(url, {"hardware_code": "cd" * 32})
        record.refresh_from_db()
        self.assertEqual(record.machine_id, HW)
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("payments:diskforge_file", args=[lic.pk, "license"])).status_code, 404)

    def test_technician_lifetime_and_invoice_customer(self):
        from .models import InvoiceSettings

        InvoiceSettings.objects.create(pk=1, enabled=True, payoneer_email="p@example.com")
        self.client.force_login(self.user)
        url = reverse("payments:invoice_request", args=["diskforge"]) + f"?edition={self.tech.pk}"
        self.client.post(url, {"company_name": "Acme Ltd", "tax_id": "123", "country": "UA", "address": "Kyiv",
                               "email": "billing@acme.test"})
        order = Order.objects.get(provider="invoice")
        order.mark_paid("bank-1")
        record = LicenseOrder.objects.get()
        self.assertEqual((record.edition, record.lifetime_upgrades, record.updates_until, record.machine_id),
                         ("technician", True, None, ""))
        self.assertEqual((record.customer_kind, record.company, record.email), ("company", "Acme Ltd", "billing@acme.test"))
        self.assertTrue(record.payment_reference.startswith("invoice "))
        with self.captureOnCommitCallbacks(execute=True):
            issued, _ = confirm_payment_and_issue(record.pk, actor=self.admin)
        self.assertEqual(mail.outbox[-1].to, ["billing@acme.test"])
        self.assertIn("updates_until=lifetime", __import__("base64").b64decode(
            issued.license_text.split("\n")[1]).decode())

    def test_non_diskforge_edition_and_no_key_config(self):
        plain = ProductEdition.objects.create(product=self.product, name="Other", price=Decimal("5"))
        self._pay(plain)
        self.assertFalse(LicenseOrder.objects.exists())
        _o, lic = self._pay(self.tech)
        record = LicenseOrder.objects.get()
        from django.core.exceptions import ImproperlyConfigured

        with self.settings(DISKFORGE_LICENSE_PRIVATE_KEY=""):
            with self.assertRaises(ImproperlyConfigured):
                confirm_payment_and_issue(record.pk, actor=self.admin)
        record.refresh_from_db()
        self.assertEqual(record.payment_status, "pending")  # ошибка подписи — ничего не подтверждено

    def test_staff_without_permissions_cannot_issue(self):
        from django.core.exceptions import PermissionDenied

        self._pay(self.tech)
        staff = User.objects.create_user("staff", "s@example.com", "S3cure-pass!", is_staff=True)
        with self.assertRaises(PermissionDenied):
            confirm_payment_and_issue(LicenseOrder.objects.get().pk, actor=staff)
