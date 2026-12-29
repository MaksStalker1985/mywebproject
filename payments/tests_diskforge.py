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
from django.utils import translation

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
        resp = self.client.get(reverse("payments:diskforge_file", args=[record.pk, "license"]))
        self.assertEqual(resp.content, issued.license_text.encode("ascii"))
        self.assertContains(self.client.get(reverse("accounts:cabinet")), "Файл .license")
        self.client.post(url, {"hardware_code": "cd" * 32})
        record.refresh_from_db()
        self.assertEqual(record.machine_id, HW)
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("payments:diskforge_file", args=[record.pk, "license"])).status_code, 404)

    def _issue(self, record):
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            confirm_payment_and_issue(record.pk, actor=self.admin)
        return mail.outbox[0]

    def _manual(self, number, email):
        return LicenseOrder.objects.create(external_order_id=number, customer="Client", email=email,
                                           edition="technician", payment_reference="manual")

    def test_license_email_in_language_of_the_site(self):
        subjects = {"ru": "Ваша лицензия DiskForge", "en": "Your DiskForge", "uk": "Ваша ліцензія DiskForge"}
        for lang, subject in subjects.items():
            with self.subTest(lang):
                user = User.objects.create_user(f"u-{lang}", f"{lang}@example.com", "S3cure-pass!")
                self.client.force_login(user)
                with translation.override(lang):  # адреса /ru/…, /en/…, /uk/…
                    self.client.post(reverse("payments:checkout", args=["diskforge"]), {"edition": self.tech.pk})
                    order = Order.objects.get(user=user)
                    self.client.post(reverse("payments:demo_checkout", args=[order.pk]), {"action": "pay"})
                self.assertEqual(order.language, lang)
                # Лицензию выдаёт администратор в русской Панели — письмо всё равно на языке покупателя
                msg = self._issue(LicenseOrder.objects.get(email=user.email))
                self.assertIn(subject, msg.subject)
                self.assertIn(f"/{lang}/accounts/", msg.body)
                # Перевыпуск — заказ, созданный вручную
                self.assertIn(subject, self._issue(self._manual(f"reissue-{lang}", user.email.upper())).subject)

    def test_license_email_is_english_when_language_is_unknown(self):
        msg = self._issue(self._manual("manual-1", "new@example.com"))
        self.assertIn("Your DiskForge", msg.subject)
        self.assertNotRegex(msg.subject + msg.body, "[А-Яа-я]")
        _order, lic = self._pay(self.tech)
        Order.objects.update(language="")  # заказ, оформленный до того, как сайт стал запоминать язык
        self.assertIn("Your DiskForge",
                      self._issue(LicenseOrder.objects.get(external_order_id=f"tv-license-{lic.pk}")).subject)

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


@override_settings(MEDIA_ROOT=os.path.join(TMP, "media"), DEBUG=True, PAYMENTS_PROVIDER="demo",
                   PAYMENTS_CURRENCY="USD", DISKFORGE_LICENSE_PRIVATE_KEY=KEY_PATH,
                   DISKFORGE_LICENSE_PUBLIC_KEY_HEX=PUBLIC_HEX, INVOICES_ENABLED=True)
class DiskForgeCompanyTests(TestCase):
    """Company — места Technician по цене за место; Corporate — по запросу."""

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("firm", "firm@example.com", "S3cure-pass!")
        self.admin = User.objects.create_superuser("admin", "a@example.com", "S3cure-pass!")
        self.product = Product.objects.create(kind="software", slug="diskforge", title="DiskForge",
                                              price=Decimal("65"), is_published=True)
        self.product.file.name = "downloads/df.bin"
        self.product.save()
        from django.core.management import call_command
        from io import StringIO
        call_command("setup_diskforge_editions", stdout=StringIO())
        call_command("setup_diskforge_editions", stdout=StringIO())  # повторный запуск — без дублей
        self.eds = {e.display_name: e for e in self.product.editions.all()}
        for name, price in (("Personal", "65"), ("Technician", "249"), ("Company", "199")):
            self.eds[name].price = Decimal(price)
            self.eds[name].save()

    def test_setup_command(self):
        self.assertEqual(sorted(self.eds), ["Company", "Corporate", "Personal", "Technician"])
        self.assertTrue(self.eds["Company"].per_unit)
        self.assertEqual(self.eds["Company"].diskforge_edition, "technician")
        self.assertEqual(self.eds["Personal"].diskforge_edition, "personal")
        self.assertIsNone(self.eds["Corporate"].price)
        self.assertTrue(all(e.term and not e.term.period for e in self.eds.values()))  # бессрочно
        page = self.client.get("/ru/catalog/diskforge/").content.decode()
        self.assertIn("за место", page)
        self.assertIn('id="pay-qty-input"', page)
        self.assertIn("Запросить предложение", page)

    def test_company_seats_each_get_own_license(self):
        self.client.force_login(self.user)
        company = self.eds["Company"]
        self.client.post(reverse("payments:checkout", args=["diskforge"]), {"edition": company.pk, "quantity": "3"})
        order = Order.objects.filter(user=self.user).latest("pk")
        self.assertEqual((order.quantity, order.amount), (3, Decimal("597")))
        self.assertEqual(order.item_title, "DiskForge Company × 3")
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("payments:demo_checkout", args=[order.pk]), {"action": "pay"})
        lic = License.objects.get(order=order)
        records = LicenseOrder.objects.filter(external_order_id__startswith=f"tv-license-{lic.pk}").order_by("pk")
        self.assertEqual([r.external_order_id for r in records],
                         [f"tv-license-{lic.pk}", f"tv-license-{lic.pk}-2", f"tv-license-{lic.pk}-3"])
        self.assertTrue(all(r.edition == "technician" and r.amount == Decimal("199") for r in records))
        with self.captureOnCommitCallbacks(execute=True):
            for r in records:
                confirm_payment_and_issue(r.pk, actor=self.admin)
        self.assertEqual(len([m for m in mail.outbox if m.attachments]), 3)
        cabinet = self.client.get(reverse("accounts:cabinet")).content.decode()
        self.assertIn("Место 3", cabinet)
        for r in records:
            self.assertEqual(self.client.get(reverse("payments:diskforge_file", args=[r.pk, "license"])).status_code, 200)
        # Чужой заказ DiskForge не скачать
        self.client.force_login(User.objects.create_user("other", "o@example.com", "S3cure-pass!"))
        self.assertEqual(self.client.get(reverse("payments:diskforge_file", args=[records[0].pk, "license"])).status_code, 404)

    def test_quantity_is_clamped_and_ignored_for_other_editions(self):
        self.client.force_login(self.user)
        self.client.post(reverse("payments:checkout", args=["diskforge"]), {"edition": self.eds["Company"].pk, "quantity": "999"})
        self.assertEqual(Order.objects.filter(user=self.user).latest("pk").quantity, 100)
        self.client.post(reverse("payments:checkout", args=["diskforge"]), {"edition": self.eds["Technician"].pk, "quantity": "5"})
        order = Order.objects.filter(user=self.user).latest("pk")
        self.assertEqual((order.quantity, order.amount), (1, Decimal("249")))

    def test_invoice_for_seats(self):
        from .models import InvoiceSettings

        seller = InvoiceSettings.load()
        seller.enabled = True
        seller.bank_details = "Bank: Test Bank\nIBAN: DE00 0000"
        seller.save()
        self.client.force_login(self.user)
        url = reverse("payments:invoice_request", args=["diskforge"]) + f"?edition={self.eds['Company'].pk}&quantity=4"
        page = self.client.get(url)
        self.assertContains(page, 'name="quantity" value="4"')
        self.assertContains(page, "796")
        resp = self.client.post(url, {"quantity": "4", "company_name": "Firm LLC", "tax_id": "12345678", "country": "Ukraine",
                                      "address": "Kyiv", "email": "firm@example.com", "comment": ""})
        order = Order.objects.filter(user=self.user).latest("pk")
        self.assertEqual((order.quantity, order.amount, order.provider), (4, Decimal("796"), "invoice"), resp)
        invoice = self.client.get(reverse("payments:invoice", args=[order.pk])).content.decode()
        self.assertIn("DiskForge Company", invoice)
        self.assertIn("<td>4</td>", invoice)
