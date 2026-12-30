"""Лицензии DiskForge: заказ сайта → заказ DiskForge → выдача администратором → письмо и кабинет.
Ключ — временная пара, созданная в тесте; ключ издателя не используется."""
import atexit
import base64
import datetime
import os
import shutil
import tempfile
from decimal import Decimal

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from catalog.models import LicenseTerm, Product, ProductEdition, SubscriptionType
from diskforge_licensing.models import IssuedLicense, LicenseOrder
from diskforge_licensing.services import confirm_payment_and_issue
from diskforge_licensing.signing import activation_code

from . import diskforge, licensing
from .models import License, Order

TMP = tempfile.mkdtemp(prefix="tv-df-")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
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
        from io import StringIO
        call_command("setup_diskforge_editions", stdout=StringIO())
        call_command("setup_diskforge_editions", stdout=StringIO())  # повторный запуск — без дублей
        self.eds = {e.display_name: e for e in self.product.editions.all()}
        for name, price in (("Personal", "65"), ("Technician", "249"), ("Company", "199")):
            self.eds[name].price = Decimal(price)
            self.eds[name].save()

    def test_setup_command(self):
        self.assertEqual(sorted(self.eds), ["Company", "Corporate", "Corporate, 1 год", "Personal", "Personal, 1 год",
                                            "Technician", "Technician, 1 год"])
        self.assertEqual((self.eds["Corporate"].diskforge_edition, self.eds["Corporate"].per_unit), ("corporate", True))
        yearly = [e for name, e in self.eds.items() if "1 год" in name]
        self.assertTrue(all(e.term.period == "year" and not e.is_active and e.price is None for e in yearly))
        self.assertTrue(self.eds["Company"].per_unit)
        self.assertEqual(self.eds["Company"].diskforge_edition, "technician")
        self.assertEqual(self.eds["Personal"].diskforge_edition, "personal")
        self.assertIsNone(self.eds["Corporate"].price)
        self.assertTrue(all(e.term and not e.term.period for e in self.eds.values() if e not in yearly))  # бессрочно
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


@override_settings(MEDIA_ROOT=os.path.join(TMP, "media"), DEBUG=True, PAYMENTS_PROVIDER="demo",
                   PAYMENTS_CURRENCY="USD", DISKFORGE_LICENSE_PRIVATE_KEY=KEY_PATH,
                   DISKFORGE_LICENSE_PUBLIC_KEY_HEX=PUBLIC_HEX)
class DiskForgeTermsTests(TestCase):
    """Personal, Technician и Corporate — бессрочные и с определённым сроком действия."""

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("firm", "firm@example.com", "S3cure-pass!")
        self.admin = User.objects.create_superuser("admin", "a@example.com", "S3cure-pass!")
        self.product = Product.objects.create(kind="software", slug="diskforge", title="DiskForge",
                                              price=Decimal("65"), is_published=True)
        self.forever = LicenseTerm.objects.filter(period="").first()
        self.year = LicenseTerm.objects.get(period="year")
        self.client.force_login(self.user)

    def _edition(self, kind, term, name=None, **extra):
        stype = SubscriptionType.objects.create(name=name or f"{kind}-{term.period or 'forever'}", term=term)
        return ProductEdition.objects.create(product=self.product, subscription_type=stype, price=Decimal("50"),
                                             diskforge_edition=kind, **extra)

    def _pay(self, edition, **post):
        self.client.post(reverse("payments:checkout", args=["diskforge"]), {"edition": edition.pk, **post})
        order = Order.objects.filter(user=self.user, edition=edition).latest("pk")
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("payments:demo_checkout", args=[order.pk]), {"action": "pay"})
        return order, License.objects.get(order=order)

    def _issue(self, record):
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            issued, _created = confirm_payment_and_issue(record.pk, actor=self.admin)
        payload = base64.b64decode(issued.license_text.splitlines()[1]).decode()
        return dict(line.split("=", 1) for line in payload.splitlines()), mail.outbox[0].body

    def test_every_edition_with_and_without_term(self):
        for kind in ("personal", "technician", "corporate"):
            for term in (self.forever, self.year):
                with self.subTest(kind=kind, term=term.name):
                    _order, lic = self._pay(self._edition(kind, term))
                    LicenseOrder.objects.filter(external_order_id=f"tv-license-{lic.pk}").update(
                        machine_id=HW if kind == "personal" else "",
                        **({"corporate_machines": HW, "company": "Firm"} if kind == "corporate" else {}))
                    record = LicenseOrder.objects.get(external_order_id=f"tv-license-{lic.pk}")
                    fields, body = self._issue(record)
                    self.assertEqual(fields["edition"], kind)
                    self.assertEqual(fields["machine"], "any" if kind == "technician" else HW)
                    if term == self.year:
                        end = lic.expires_at.astimezone(datetime.timezone.utc).date()
                        self.assertEqual((fields["expires_on"], fields["updates_until"]), (str(end), str(end)))
                        self.assertIn("включительно (UTC)", body)
                    else:
                        self.assertNotIn("expires_on", fields)  # прежний формат: подходит и старым версиям
                        self.assertIn("бессрочно", body)
                    self.assertEqual("2.2.8" in body, term == self.year or kind == "corporate")

    def test_corporate_is_one_key_for_paid_computers(self):
        edition = self._edition("corporate", self.year, per_unit=True)
        order, lic = self._pay(edition, quantity="2")
        record = LicenseOrder.objects.get()
        self.assertEqual((record.amount, record.customer_kind, order.quantity), (Decimal("100"), "company", 2))
        self.assertIn("список компьютеров", mail.outbox[-1].body)
        self.assertContains(self.client.get(reverse("accounts:cabinet")), "(до 2)")
        url = reverse("payments:diskforge_hardware", args=[lic.pk])
        a, b, c = "aa" * 32, "bb" * 32, "cc" * 32

        def save(codes, company="Firm LLC"):
            self.client.post(url, {"record": record.pk, "hardware_code": codes, "company": company})
            record.refresh_from_db()
            return record.corporate_machines.split()

        self.assertEqual(save(f"{a}\n{b}\n{c}"), [])  # оплачено только два
        self.assertEqual(save(f"{a}\nwrong"), [])
        self.assertEqual(save(a, company=""), [])
        self.assertEqual(save(f" {b.upper()} \r\n{a}\r\n{a}"), [a, b])
        fields, body = self._issue(record)
        self.assertEqual((fields["machine"], fields["seats"]), (f"{a},{b}", "2"))
        self.assertEqual(base64.b64decode(fields["company"]).decode(), "Firm LLC")
        self.assertIn("Компьютеров в лицензии: 2", body)
        self.assertEqual(save(a), [a, b])  # выданную не изменить
        self.assertContains(self.client.get(reverse("accounts:cabinet")), "компьютеров: 2")

    def test_corporate_quantity_limit(self):
        Product.objects.filter(pk=self.product.pk).update(file="downloads/df.exe")
        edition = self._edition("corporate", self.forever, per_unit=True)
        self.client.post(reverse("payments:checkout", args=["diskforge"]), {"edition": edition.pk, "quantity": "90"})
        self.assertEqual(Order.objects.get().quantity, 64)
        self.assertContains(self.client.get("/ru/catalog/diskforge/"), 'max="64"')

    def test_subscription_renewal_prepares_new_key(self):
        monthly = LicenseTerm.objects.create(name="Подписка", period="month", period_count=1, auto_renew=True)
        order, lic = self._pay(self._edition("personal", monthly), hardware_code=HW)
        record = LicenseOrder.objects.get()
        # Ключ ещё не выдан — продлевается его срок, второй заказ не нужен
        licensing.renew_subscription("demo", lic.subscription_id, "p2", Decimal("50"), "USD")
        lic.refresh_from_db()
        record.refresh_from_db()
        self.assertEqual(record.expires_on, lic.expires_at.astimezone(datetime.timezone.utc).date())
        self.assertEqual(LicenseOrder.objects.count(), 1)
        first, _body = self._issue(record)
        # Выдан — нужен новый ключ на новый срок, его подтверждает администратор
        for _repeat in range(2):
            renewal = licensing.renew_subscription("demo", lic.subscription_id, "p3", Decimal("50"), "USD")
        new = LicenseOrder.objects.get(external_order_id=f"tv-license-{lic.pk}-r{renewal.pk}")
        self.assertEqual((new.machine_id, new.payment_status, new.payment_reference), (HW, "pending", "p3"))
        self.assertEqual(diskforge.site_order_for(new), renewal)
        page = self.client.get(reverse("accounts:cabinet")).content.decode()
        self.assertIn("новая лицензия готовится", page)
        self.assertIn(reverse("payments:diskforge_file", args=[record.pk, "license"]), page)  # прежняя ещё доступна
        second, _body = self._issue(new)
        self.assertGreater(second["expires_on"], first["expires_on"])
        page = self.client.get(reverse("accounts:cabinet")).content.decode()
        self.assertIn(reverse("payments:diskforge_file", args=[new.pk, "license"]), page)
        self.assertNotIn(reverse("payments:diskforge_file", args=[record.pk, "license"]), page)

    def test_expired_license_is_not_issued(self):
        _order, _lic = self._pay(self._edition("technician", self.year))
        LicenseOrder.objects.update(expires_on=datetime.date(2026, 1, 1))
        with self.assertRaises(ValidationError):
            confirm_payment_and_issue(LicenseOrder.objects.get().pk, actor=self.admin)
        self.assertFalse(IssuedLicense.objects.exists())

    def test_setup_command_keeps_renamed_editions(self):
        call_command("setup_diskforge_editions", verbosity=0)
        renamed = {"Personal": ("Персональная", "25", True), "Technician": ("Техническая", "65", False),
                   "Company": ("Компания", None, True), "Personal, 1 год": ("Персональная на год", "10", False)}
        for old, (new, price, per_unit) in renamed.items():
            edition = self.product.editions.get(subscription_type__name=old)
            SubscriptionType.objects.filter(pk=edition.subscription_type_id).update(name=new)
            ProductEdition.objects.filter(pk=edition.pk).update(price=price, per_unit=per_unit)
        # Corporate из прежней версии команды: места Technician
        corporate = self.product.editions.filter(subscription_type__name="Corporate")
        corporate.update(diskforge_edition="technician", per_unit=False)
        before = list(self.product.editions.order_by("pk").values())
        call_command("setup_diskforge_editions", verbosity=0)
        self.assertEqual((corporate.get().diskforge_edition, corporate.get().per_unit), ("corporate", True))
        for row in before:
            if row["id"] == corporate.get().pk:
                row.update(diskforge_edition="corporate", per_unit=True)
        self.assertEqual(list(self.product.editions.order_by("pk").values()), before)  # ни дублей, ни правок
