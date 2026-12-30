import json
import shutil
import tempfile
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from catalog.models import LicenseTerm, LicenseUpdatePolicy, Product, ProductEdition, SubscriptionType

from .models import InvoiceSettings, Order, PromoCode

MEDIA = tempfile.mkdtemp(prefix="tv-editions-")


@override_settings(MEDIA_ROOT=MEDIA, DEBUG=True, PAYMENTS_PROVIDER="demo", PAYMENTS_CURRENCY="EUR")
class EditionTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        cache.clear()
        self.addCleanup(translation.activate, "ru")
        self.user = User.objects.create_user("buyer", "b@example.com", "S3cure-pass!")
        self.product = Product.objects.create(kind="software", slug="df", title="DiskForge", price=Decimal("1"),
                                              is_published=True, pay_invoice=True)
        self.product.file.save("df-ed.zip", ContentFile(b"x"))
        self.personal = ProductEdition.objects.create(product=self.product, name="Personal", price=Decimal("65"),
                                                      description="Для дома", description_en="For home",
                                                      features="Один компьютер\nОбновления", is_default=True, order=1)
        self.tech = ProductEdition.objects.create(product=self.product, name="Technician", price=Decimal("150"), order=2)
        self.business = ProductEdition.objects.create(product=self.product, name="Business", price=None, order=3)
        self.url = reverse("payments:checkout", args=["df"])

    def _product(self):
        return Product.objects.get(pk=self.product.pk)

    def test_product_price_follows_cheapest_edition(self):
        p = self._product()
        self.assertEqual((p.price, p.price_from), (Decimal("65"), True))
        self.tech.price = Decimal("65")
        self.tech.save()
        self.assertFalse(self._product().price_from)
        self.personal.delete()
        self.assertEqual(self._product().price, Decimal("65"))
        self.assertIn("от", self.client.get("/ru/catalog/").content.decode())

    def test_only_one_default(self):
        self.tech.is_default = True
        self.tech.save()
        self.assertEqual(list(self.product.editions.filter(is_default=True)), [self.tech])

    def test_product_page_editions_dialog_and_corporate(self):
        page = self.client.get("/en/catalog/df/").content.decode()
        self.assertIn('id="editions"', page)
        self.assertIn("For home", page)
        self.assertIn('data-edition="%d"' % self.tech.pk, page)
        self.assertIn("Price on request", page)
        self.assertIn('name="edition-choice" value="%d" checked' % self.personal.pk, page)
        self.assertIn("topic=corporate", page)
        self.assertIn("from", page)
        ld = page.split('<script type="application/ld+json">', 1)[1].split("</script>", 1)[0]
        offers = json.loads(ld)[0]["offers"]
        self.assertEqual([(o["name"], o["price"]) for o in offers],
                         [("DiskForge Personal", "65.00"), ("DiskForge Technician", "150.00")])

    def test_explicit_choice_of_permanent_or_timed_license(self):
        page = self.client.get("/en/catalog/df/").content.decode()
        self.assertNotIn('class="license-kind"', page)  # все издания бессрочные — выбирать не из чего
        year = LicenseTerm.objects.get(period="year")
        stype = SubscriptionType.objects.create(name="Personal на год", name_en="Personal yearly", term=year)
        timed = ProductEdition.objects.create(product=self.product, subscription_type=stype, price=Decimal("20"), order=4)
        page = self.client.get("/en/catalog/df/").content.decode()
        for name in ("license-kind", "page-license-kind"):
            self.assertIn(f'name="{name}" value="permanent" checked', page)
            self.assertIn(f'name="{name}" value="timed">', page)
        self.assertIn("Permanent license", page)
        self.assertIn("Time-limited license", page)
        self.assertEqual(page.count('class="edition-option" hidden'), 1)  # в окне — издания выбранного типа
        # Ссылка на срочное издание сразу открывает его тип
        page = self.client.get(f"/en/catalog/df/?edition={timed.pk}").content.decode()
        self.assertIn('name="license-kind" value="timed" checked', page)
        self.assertEqual(page.count('class="edition-option" hidden'), 2)
        # Срок виден перед запросом счёта и попадает в заказ
        self.client.force_login(self.user)
        self.client.post(self.url, {"edition": timed.pk})
        self.assertEqual(Order.objects.get().term, year)
        # Срочное издание без цены: на странице выбор есть, в окне покупки — нет
        ProductEdition.objects.filter(pk=timed.pk).update(price=None)
        page = self.client.get("/en/catalog/df/").content.decode()
        self.assertIn('name="page-license-kind"', page)
        self.assertNotIn('name="license-kind" value', page)

    def test_license_facts_match_editions(self):
        """«Бессрочная» и «все обновления» рядом с ценой — только если это верно для каждого издания."""
        Product.objects.filter(pk=self.product.pk).update(
            license_term=LicenseTerm.objects.filter(period="").first(), license_devices=1,
            license_updates=LicenseUpdatePolicy.objects.first(), license_note="Своя строка")
        updates = LicenseUpdatePolicy.objects.first().name
        self.assertEqual(self._product().license_points,
                         ["Лицензия: бессрочная", "Компьютеров на одну лицензию: 1", updates, "Своя строка"])
        year = SubscriptionType.objects.create(name="На год", term=LicenseTerm.objects.get(period="year"))
        ProductEdition.objects.create(product=self.product, subscription_type=year, price=Decimal("5"), order=4)
        expected = ["Лицензия: бессрочная или на срок — на выбор", "Компьютеров на одну лицензию: 1", "Своя строка"]
        self.assertEqual(self._product().license_points, expected)
        page = self.client.get("/ru/catalog/df/").content.decode()
        self.assertNotIn("<li>Лицензия: бессрочная</li>", page)
        self.assertNotIn(f"<li>{updates}</li>", page)
        ProductEdition.objects.filter(subscription_type=None).update(is_active=False)
        self.assertEqual(self._product().license_points, expected[1:])
        # Подписка с автопродлением: «без подписки» писать нельзя
        self.assertIn("Разовая оплата, без подписки", [str(t) for _i, t in self._product().trust_points])
        year.term = LicenseTerm.objects.create(name="Подписка", period="month", period_count=1, auto_renew=True)
        year.save()
        self.assertNotIn("Разовая оплата, без подписки", [str(t) for _i, t in self._product().trust_points])

    def test_checkout_charges_edition_price(self):
        self.client.force_login(self.user)
        self.client.post(self.url, {"edition": self.tech.pk})
        order = Order.objects.get()
        self.assertEqual((order.amount, order.edition, order.edition_name), (Decimal("150"), self.tech, "Technician"))
        self.assertEqual(order.item_title, "DiskForge Technician")

    def test_checkout_default_and_bad_editions(self):
        self.client.force_login(self.user)
        self.client.post(self.url)
        self.assertEqual(Order.objects.get().edition, self.personal)
        resp = self.client.post(self.url, {"edition": self.business.pk})  # «по запросу» не продаётся
        self.assertRedirects(resp, "/ru/catalog/df/?buy=1", fetch_redirect_response=False)
        other = Product.objects.create(kind="software", slug="o", title="O", price=Decimal("5"), is_published=True)
        foreign = ProductEdition.objects.create(product=other, name="X", price=Decimal("1"))
        self.client.post(self.url, {"edition": foreign.pk})
        self.assertEqual(Order.objects.count(), 1)

    def test_buy_another_edition_but_not_the_same(self):
        Order.objects.create(user=self.user, product=self.product, edition=self.personal, edition_name="Personal",
                             amount=Decimal("65"), currency="EUR", provider="demo", status=Order.Status.PAID)
        self.client.force_login(self.user)
        self.client.post(self.url, {"edition": self.personal.pk})
        self.assertEqual(Order.objects.count(), 1)
        page = self.client.get("/ru/catalog/df/").content.decode()
        self.assertIn("Куплено: Personal", page)
        self.assertIn("Уже у вас", page)
        self.assertIn('name="edition"', page)  # окно оплаты есть — можно докупить Technician
        self.client.post(self.url, {"edition": self.tech.pk})
        self.assertEqual(Order.objects.filter(edition=self.tech).count(), 1)

    def test_old_orders_without_edition_count_as_default(self):
        Order.objects.create(user=self.user, product=self.product, amount=Decimal("65"), currency="EUR",
                             provider="demo", status=Order.Status.PAID)
        self.assertEqual(self.product.purchased_edition_ids(self.user), {self.personal.pk})

    def test_promo_returns_prices_of_all_editions(self):
        promo = PromoCode.objects.create(code="TEN", percent=10, all_products=True)
        self.assertTrue(promo.pk)
        resp = self.client.post(reverse("payments:apply_promo", args=["df"]), {"promo": "TEN", "edition": self.tech.pk},
                                HTTP_ACCEPT="application/json")
        data = resp.json()
        self.assertEqual(data["price"], "135")
        self.assertEqual(data["editions"][str(self.personal.pk)]["price"], "58,50")
        self.assertNotIn(str(self.business.pk), data["editions"])

    def test_invoice_for_edition(self):
        seller = InvoiceSettings.load()
        seller.enabled = True
        seller.bank_details = "Bank: Test"
        seller.save()
        self.client.force_login(self.user)
        url = reverse("payments:invoice_request", args=["df"]) + f"?edition={self.tech.pk}"
        self.assertContains(self.client.get(url), "DiskForge Technician")
        self.client.post(url, {"company_name": "ACME", "tax_id": "1", "country": "UA", "address": "Kyiv",
                               "email": "billing@acme.test", "comment": ""})
        order = Order.objects.get()
        self.assertEqual((order.provider, order.edition, order.amount), ("invoice", self.tech, Decimal("150")))

    def test_only_on_request_goes_to_corporate_contact(self):
        ProductEdition.objects.filter(price__isnull=False).update(is_active=False)
        self.client.force_login(self.user)
        resp = self.client.post(self.url)
        self.assertEqual(resp.status_code, 302)
        self.assertIn("topic=corporate", resp["Location"])
        self.assertFalse(Order.objects.exists())

    def test_corporate_contact_prefill(self):
        page = self.client.get(f"/ru/contact/?topic=corporate&product={self.product.pk}&edition={self.tech.pk}")
        html = page.content.decode()
        self.assertIn("Издание: Technician", html)
        self.assertIn("Количество лицензий", html)
        self.assertIn('value="corporate" selected', html)

    def test_corporate_switch(self):
        Product.objects.filter(pk=self.product.pk).update(corporate_orders=False)
        self.assertNotIn("topic=corporate", self.client.get("/ru/catalog/df/").content.decode())

    def test_pricing_page_lists_editions(self):
        page = self.client.get("/en/pricing/").content.decode()
        self.assertIn("Technician", page)
        self.assertIn("on request", page)
        self.assertIn("#editions", page)
        self.assertIn("topic=corporate", page)

    def test_panel_editions(self):
        admin = User.objects.create_superuser("admin", "a@example.com", "S3cure-pass!")
        self.client.force_login(admin)
        page = self.client.get(reverse("dashboard:product_editions", args=[self.product.pk]))
        self.assertContains(page, "Technician")
        resp = self.client.post(reverse("dashboard:product_edition_create", args=[self.product.pk]),
                                {"name": "Pro", "price": "40", "order": 5, "is_active": "on"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self._product().price, Decimal("40"))
        resp = self.client.post(reverse("dashboard:product_edition_create", args=[self.product.pk]),
                                {"name": "pro", "price": "-1", "order": 5})
        self.assertContains(resp, "уже есть издание")
        self.assertContains(resp, "больше нуля")
