"""Панель → Заказы: ручная смена статуса (оплачен, ожидает проверки, не оплачен) и доступ к скачиванию."""
import datetime
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from catalog.models import LicenseTerm, Product
from payments.models import License, Order


class OrderStatusTests(TestCase):
    def setUp(self):
        cache.clear()
        self.staff = User.objects.create_user("staff", "s@example.com", "S3cure-pass!", is_staff=True)
        self.buyer = User.objects.create_user("buyer", "b@example.com", "S3cure-pass!")
        self.product = Product.objects.create(kind="software", slug="tool", title="Tool", short_description="s",
                                              description="d", price=Decimal("10"))
        self.order = self._order()
        self.client.force_login(self.staff)

    def _order(self, **kw):
        return Order.objects.create(**{"user": self.buyer, "product": self.product, "amount": Decimal("10"),
                                       "currency": "USD", "provider": "paddle", "provider_payment_id": "txn_1", **kw})

    def _set(self, status, order=None):
        order = order or self.order
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.post(reverse("dashboard:order_status", args=[order.pk]), {"status": status}, follow=True)
        order.refresh_from_db()
        return resp

    def _access(self):
        return Product.objects.get(pk=self.product.pk).is_available_to(User.objects.get(pk=self.buyer.pk))

    def test_full_cycle(self):
        self._set("paid")
        self.assertEqual(self.order.status, "paid")
        self.assertIsNotNone(self.order.paid_at)
        self.assertTrue(self._access())
        self.assertEqual(len(mail.outbox), 1)
        for status in ("review", "pending"):
            self._set(status)
            self.assertEqual((self.order.status, self.order.paid_at), (status, None))
            self.assertFalse(self._access())
        self._set("paid")
        self.assertTrue(self._access())
        self.assertEqual(License.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)  # письмо о покупке повторно не уходит

    def test_list_shows_control(self):
        page = self.client.get(reverse("dashboard:orders"))
        self.assertContains(page, reverse("dashboard:order_status", args=[self.order.pk]))
        self.assertContains(page, "Ожидает проверки")

    def test_only_staff_and_known_statuses(self):
        self._set("refunded")
        self.assertEqual(self.order.status, "pending")
        self.client.force_login(self.buyer)
        self.client.post(reverse("dashboard:order_status", args=[self.order.pk]), {"status": "paid"})
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "pending")

    def test_review_is_not_opened_by_provider(self):
        self._set("review")
        self.assertFalse(self.order.mark_paid("txn_1"))
        self.assertEqual(self.order.status, "review")
        self.client.force_login(self.buyer)
        page = self.client.get(reverse("payments:result", args=[self.order.pk]))
        self.assertContains(page, "Мы проверяем оплату")
        self.assertNotContains(page, "Попробовать снова")

    def test_refunded_by_provider_is_final(self):
        self._set("paid")
        self.order.mark_refunded("adj_1")
        self._set("paid")
        self.assertEqual(self.order.status, "refunded")
        self.assertFalse(self.order.mark_paid("txn_1"))  # повторный webhook об оплате
        self.assertFalse(self._access())

    def test_invoice_refund_mark_can_be_undone(self):
        order = self._order(provider="invoice", provider_payment_id="")
        self._set("paid", order)
        order.mark_refunded("manual-1")
        self._set("paid", order)
        self.assertEqual((order.status, order.refund_id, order.refunded_at), ("paid", "", None))
        self.assertTrue(self._access())

    def test_refund_from_review(self):
        self._set("paid")
        self._set("review")
        with mock.patch("payments.providers.PaddleProvider.__init__", return_value=None), \
                mock.patch("payments.providers.PaddleProvider.refund", return_value="adj_2"):
            self.client.post(reverse("dashboard:order_refund", args=[self.order.pk]))
        self.order.refresh_from_db()
        self.assertEqual((self.order.status, self.order.refund_id), ("refunded", "adj_2"))

    def test_renewal_term_moves_once(self):
        term = LicenseTerm.objects.create(name="Month", period="month", period_count=1)
        first = self._order(term=term, recurring=True, subscription_id="sub", provider_payment_id="t0")
        first.mark_paid("t0")
        renewal = self._order(term=term, recurring=True, subscription_id="sub", provider_payment_id="t1",
                              status="paid", paid_at=timezone.now(), renews=first.licenses.get())
        extended = first.licenses.get().expires_at
        self._set("review", renewal)
        reduced = first.licenses.get().expires_at
        self.assertLess(reduced, extended)
        renewal.mark_refunded("adj")  # срок уже откатан при снятии оплаты
        self.assertEqual(first.licenses.get().expires_at, reduced)
        self.assertGreater(reduced, timezone.now() + datetime.timedelta(days=20))
