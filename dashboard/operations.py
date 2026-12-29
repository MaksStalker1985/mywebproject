"""Действия администратора: общая логика для Панели (dashboard.views) и API программы (adminapi).

Функции не проверяют права — это делает вызывающий код. Результат — Outcome: удалось ли действие и
сообщения для администратора (уровни django.contrib.messages).
"""
import logging
from dataclasses import dataclass, field

from django.contrib import messages
from django.contrib.auth.models import User
from django.db.models import Count, Q, Sum
from django.utils import timezone
from django.utils.translation import gettext as _

from catalog.models import Product
from core.models import ContactMessage
from payments import invoices
from payments.diskforge import license_orders_for
from payments.forms import InvoicePaymentForm
from payments.models import License, Order, current_currency, normalize_license_key

log = logging.getLogger(__name__)


@dataclass
class Outcome:
    ok: bool = True
    messages: list = field(default_factory=list)

    def add(self, level, text):
        self.messages.append((level, text))
        return self

    def fail(self, text):
        self.ok = False
        return self.add(messages.ERROR, text)

    def show(self, request):
        for level, text in self.messages:
            messages.add_message(request, level, text)


# --- Обзор ---

def overview_stats():
    paid = Order.objects.filter(status=Order.Status.PAID)
    return {
        "games": Product.objects.filter(kind=Product.Kind.GAME).count(),
        "software": Product.objects.filter(kind=Product.Kind.SOFTWARE).count(),
        "users": User.objects.count(),
        "sales": paid.count(),
        # После смены валюты в базе есть заказы в разных валютах — выручка по каждой отдельно
        "revenue": list(paid.values("currency").annotate(total=Sum("amount")).order_by("-total")),
        "new_messages": ContactMessage.objects.filter(is_processed=False).count(),
        "downloads": Product.objects.aggregate(s=Sum("download_count"))["s"] or 0,
        "currency": current_currency(),
    }


def top_products(limit=5):
    return (Product.objects.annotate(sales=Count("orders", filter=Q(orders__status="paid")))
            .order_by("-sales", "-download_count")[:limit])


# --- Заказы ---

def has_issued_diskforge(order):
    return any(hasattr(record, "issued_license") for lic in order.licenses.all()
               for record in license_orders_for(lic))


def change_order_status(request, order, status):
    """Ручная смена статуса заказа: оплачен, ожидает проверки, не оплачен. Деньги при этом не переводятся."""
    out, pk, old = Outcome(), order.pk, order.status
    if status not in Order.MANUAL_STATUSES:
        return out.fail(_("Выберите статус заказа."))
    if not order.can_set_status:
        return out.fail(_("Деньги по заказу #%(pk)s возвращены через платёжную систему — "
                          "статус изменить нельзя.") % {"pk": pk})
    first_payment = order.receipt_sent_at is None
    if not order.set_status(status):
        return out.add(messages.INFO, _("Ничего не изменено."))
    log.info("Статус заказа %s: %s → %s (пользователь %s)", pk, old, status, request.user.pk)
    if status == Order.Status.PAID:
        if first_payment and order.provider == "invoice" and hasattr(order, "invoice"):
            invoices.notify_paid(request, order.invoice)
        return out.add(messages.SUCCESS, _("Заказ #%(pk)s оплачен: доступ к скачиванию открыт.") % {"pk": pk})
    out.add(messages.SUCCESS, _("Заказ #%(pk)s: статус «%(status)s», доступа к скачиванию нет.") % {
        "pk": pk, "status": order.get_status_display()})
    if has_issued_diskforge(order):
        out.add(messages.WARNING, _("Лицензия DiskForge по этому заказу уже выдана — "
                                    "у покупателя она продолжит работать."))
    return out


def can_refund(order):
    return order.status in {Order.Status.PAID, Order.Status.REVIEW}


def refund_order(order, reason=""):
    """Возврат денег через API платёжной системы (Paddle/Stripe); счёт — только отметка.
    Доступ к скачиванию закрывается сразу; если платёжная система отклонит возврат, webhook вернёт доступ."""
    from payments.providers import get_provider

    out, pk = Outcome(), order.pk
    try:
        refund_id = get_provider(order.provider).refund(order, reason=reason)
    except Exception as exc:
        log.exception("Возврат по заказу %s не прошёл", pk)
        return out.fail(_("Платёжная система не приняла возврат по заказу #%(pk)s: %(err)s") % {
            "pk": pk, "err": getattr(exc, "detail", None) or exc})
    order.mark_refunded(refund_id)
    if order.provider == "invoice":
        return out.add(messages.SUCCESS, _("Заказ #%(pk)s отмечен как возврат, доступ к скачиванию закрыт. "
                                           "Верните деньги покупателю вручную в Payoneer.") % {"pk": pk})
    return out.add(messages.SUCCESS, _("Возврат по заказу #%(pk)s отправлен в платёжную систему (%(id)s). "
                                       "Деньги вернутся покупателю, доступ к скачиванию закрыт.") % {
        "pk": pk, "id": refund_id})


def invoice_action(request, order, action, data):
    """Счёт, оплачиваемый через Payoneer: ссылка на оплату (link), отметка об оплате (paid), отмена (cancel)."""
    out, invoice = Outcome(), order.invoice
    if order.status != Order.Status.PENDING:
        return out.fail(_("Счёт %(number)s уже не ожидает оплаты.") % {"number": invoice.number})
    if action == "link":
        form = InvoicePaymentForm(data, instance=invoice)
        if not (form.is_valid() and form.cleaned_data["payoneer_link"]):
            return out.fail(_("Укажите корректную ссылку Payoneer."))
        form.save()
        if invoices.notify_payment_link(request, invoice):
            return out.add(messages.SUCCESS, _("Ссылка на оплату сохранена и отправлена на %(email)s.") % {
                "email": invoice.email})
        return out.add(messages.WARNING, _("Ссылка сохранена, но письмо отправить не удалось."))
    if action == "paid":
        payment_id = str(data.get("payment_id") or "").strip()[:255] or f"payoneer-{invoice.number}"
        if order.mark_paid(payment_id):
            invoices.notify_paid(request, invoice)
            out.add(messages.SUCCESS, _("Счёт %(number)s оплачен: покупателю открыт доступ и отправлено письмо.") % {
                "number": invoice.number})
    elif action == "cancel":
        order.mark(Order.Status.CANCELLED)
        out.add(messages.INFO, _("Счёт %(number)s отменён.") % {"number": invoice.number})
    return out


# --- Лицензии покупателей ---

def customer_licenses(q="", state=""):
    qs = License.objects.select_related("user", "product", "bundle", "order").order_by("-created_at")
    q = q.strip()
    if q:
        qs = qs.filter(Q(user__username__icontains=q) | Q(user__email__icontains=q) | Q(product__title__icontains=q)
                       | Q(subscription_id__icontains=q) | Q(key__icontains=normalize_license_key(q) or q.upper()))
    if state == "active":
        qs = qs.active()
    elif state == "subscriptions":
        qs = qs.filter(auto_renew=True)
    elif state == "expired":
        qs = qs.filter(expires_at__lte=timezone.now())
    elif state == "revoked":
        qs = qs.filter(revoked=True)
    return qs


LICENSE_ACTIONS = ("revoke", "restore", "reset")


def license_action(lic, action):
    """Отзыв, восстановление и сброс устройств."""
    if action == "revoke":
        lic.revoked = True
    elif action == "restore":
        lic.revoked = False
    elif action == "reset":
        lic.activations.all().delete()
    lic.save(update_fields=["revoked"])
    return Outcome().add(messages.SUCCESS, _("Лицензия обновлена."))
