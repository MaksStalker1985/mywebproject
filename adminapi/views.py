"""JSON API программы администратора: /api/admin/v1/…  Описание — docs/admin-api.md.

Права те же, что в Панели; сами действия выполняет dashboard.operations и diskforge_licensing.services.
Ключи Paddle, ключ подписи DiskForge и тексты выданных лицензий API не возвращает.
"""
import logging
from datetime import timedelta

from django.contrib import messages as levels
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext as _

from core.models import ContactMessage
from dashboard import operations
from diskforge_licensing.models import LicenseOrder
from diskforge_licensing.services import confirm_payment_and_issue, require_operator
from payments.diskforge import clean_hardware_code, clean_hardware_codes, computers_limit, site_order_for
from payments.models import License, Order

from .auth import ApiError, api, login_device, write_log
from .models import AdminLog

log = logging.getLogger(__name__)

PAGE_SIZE = 50
_LEVELS = {levels.SUCCESS: "success", levels.INFO: "info", levels.WARNING: "warning", levels.ERROR: "error"}


# --- Общее ---

def _iso(value):
    return value.isoformat() if value else None


def _page(request, qs, serialize):
    page = Paginator(qs, PAGE_SIZE).get_page(request.GET.get("page"))
    return {"items": [serialize(obj) for obj in page], "page": page.number, "pages": page.paginator.num_pages,
            "total": page.paginator.count}


def _outcome(out, **data):
    """Ответ на действие. Отказ — ошибка 409 с тем же текстом, что показала бы Панель."""
    if not out.ok:
        raise ApiError("rejected", " ".join(str(text) for _level, text in out.messages), 409, **data)
    return {"messages": [{"level": _LEVELS.get(level, "info"), "text": str(text)} for level, text in out.messages],
            **data}


def _texts(out):
    return " ".join(str(text) for _level, text in out.messages)


def _text(data, name, limit):
    value = data.get(name, "")
    if not isinstance(value, str):
        raise ApiError("invalid_request", _("Неверное значение поля «%(name)s».") % {"name": name})
    return value.strip()[:limit]


# --- Вход ---

def _me(device):
    user = device.user
    return {
        "username": user.get_username(), "is_superuser": user.is_superuser,
        "device": {"id": device.pk, "name": device.name},
        "permissions": {
            "diskforge_view": _can_view_diskforge(user),
            "diskforge_edit": user.has_perm("diskforge_licensing.change_licenseorder"),
            "diskforge_add": user.has_perms(("diskforge_licensing.change_licenseorder",
                                             "diskforge_licensing.add_licenseorder")),
            "diskforge_issue": _can_issue(user),
        },
    }


@api("POST", public=True)
def login(request):
    device, token = login_device(request)
    return {"token": token, "me": _me(device)}


@api("POST")
def logout(request):
    request.admin_device.revoke()
    write_log(request, AdminLog.Action.LOGOUT)
    return {}


@api("GET")
def me(request):
    return _me(request.admin_device)


# --- Обзор ---

def _revenue(qs):
    return [{"currency": r["currency"], "total": f"{r['total']:.2f}"}
            for r in qs.values("currency").annotate(total=Sum("amount")).order_by("-total")]


@api("GET")
def overview(request):
    stats = operations.overview_stats()
    stats["revenue"] = [{"currency": r["currency"], "total": f"{r['total']:.2f}"} for r in stats["revenue"]]
    paid = Order.objects.filter(status=Order.Status.PAID)
    today = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    periods = [("today", today), ("week", today - timedelta(days=6)), ("month", today - timedelta(days=29))]
    counts = Order.objects.aggregate(
        review=Count("pk", filter=Q(status=Order.Status.REVIEW)),
        invoices=Count("pk", filter=Q(status=Order.Status.PENDING, provider="invoice")))
    attention = {"messages": stats["new_messages"], "review": counts["review"], "invoices": counts["invoices"]}
    if _can_view_diskforge(request.user):
        attention["diskforge"] = _diskforge_pending().count()
    return {
        "stats": stats,
        "periods": [{"key": key, "sales": paid.filter(paid_at__gte=since).count(),
                     "revenue": _revenue(paid.filter(paid_at__gte=since))} for key, since in periods],
        "attention": attention,
        "top_products": [{"title": p.title, "sales": p.sales, "downloads": p.download_count}
                         for p in operations.top_products()],
        "recent_orders": [_order(o) for o in _orders_qs()[:8]],
    }


# --- Заказы ---

def _orders_qs():
    return Order.objects.select_related("user", "product", "bundle", "edition", "invoice")


def _order(o):
    invoice = getattr(o, "invoice", None)
    return {
        "id": o.pk, "title": o.item_title, "username": o.user.username, "email": o.user.email,
        "amount": str(o.amount), "currency": o.currency, "status": o.status,
        "status_display": str(o.get_status_display()), "provider": o.provider, "payment_id": o.provider_payment_id,
        "refund_id": o.refund_id, "created_at": _iso(o.created_at), "paid_at": _iso(o.paid_at),
        "refunded_at": _iso(o.refunded_at), "can_set_status": o.can_set_status,
        "can_refund": operations.can_refund(o),
        "invoice": {
            "number": invoice.number, "company": invoice.company_name, "email": invoice.email,
            "country": invoice.country, "tax_id": invoice.tax_id, "comment": invoice.comment,
            "due_date": invoice.due_date.isoformat(), "is_overdue": invoice.is_overdue,
            "payoneer_link": invoice.payoneer_link, "can_edit": o.status == Order.Status.PENDING,
        } if invoice and o.provider == "invoice" else None,
    }


def _get_order(request, pk, **filters):
    """Заказ для действия. Программа присылает статус, который видел администратор: если заказ за это время
    изменился (оплата пришла, другой сотрудник оформил возврат), действие не выполняется."""
    order = get_object_or_404(_orders_qs(), pk=pk, **filters)
    if request.data.get("expected_status") != order.status:
        raise ApiError("stale", _("Заказ #%(pk)s изменился: сейчас «%(status)s». Проверьте его и повторите.") % {
            "pk": pk, "status": order.get_status_display()}, 409, order=_order(order))
    return order


@api("GET")
def orders(request):
    qs = _orders_qs()
    status, q = request.GET.get("status", ""), request.GET.get("q", "").strip()
    if status:
        qs = qs.filter(status=status)
    if request.GET.get("provider") == "invoice":
        qs = qs.filter(provider="invoice")
    if q:
        found = (Q(user__username__icontains=q) | Q(user__email__icontains=q) | Q(provider_payment_id__icontains=q)
                 | Q(product__title__icontains=q) | Q(bundle__title__icontains=q)
                 | Q(invoice__company_name__icontains=q) | Q(invoice__email__icontains=q))
        number = q.lstrip("#").rsplit("-", 1)[-1]  # «#12», «12» или номер счёта TV-2026-00012
        if number.isascii() and number.isdigit() and len(number) < 16:
            found |= Q(pk=int(number))
        qs = qs.filter(found)
    return _page(request, qs, _order)


@api("POST")
def order_status(request, pk):
    order = _get_order(request, pk)
    old, new = order.status, _text(request.data, "status", 20)
    out = operations.change_order_status(request, order, new)
    write_log(request, AdminLog.Action.ORDER_STATUS, f"#{pk}", out.ok, f"{old} → {new}")
    return _outcome(out, order=_order(order))


@api("POST")
def order_refund(request, pk):
    order = _get_order(request, pk)
    if not operations.can_refund(order):
        raise ApiError("rejected", _("Возврат возможен только для оплаченного заказа."), 409, order=_order(order))
    reason = _text(request.data, "reason", 200)
    out = operations.refund_order(order, reason=reason)
    details = f"{order.amount} {order.currency}, {order.provider}. {_texts(out)}"
    write_log(request, AdminLog.Action.ORDER_REFUND, f"#{pk}", out.ok, f"{details} {reason}".strip())
    return _outcome(out, order=_order(order))


@api("POST")
def order_invoice(request, pk):
    order = _get_order(request, pk, provider="invoice", invoice__isnull=False)
    action = _text(request.data, "action", 10)
    if action not in ("link", "paid", "cancel"):
        raise ApiError("invalid_request", _("Неизвестное действие."))
    data = {"payoneer_link": _text(request.data, "payoneer_link", 500),
            "payment_id": _text(request.data, "payment_id", 255)}
    out = operations.invoice_action(request, order, action, data)
    write_log(request, AdminLog.Action.ORDER_INVOICE, f"#{pk}", out.ok, f"{action}. {_texts(out)}")
    # Форма с неверной ссылкой меняет объект в памяти — в ответ идут данные из базы
    return _outcome(out, order=_order(get_object_or_404(_orders_qs(), pk=pk)))


# --- Лицензии покупателей ---

def _license(lic):
    return {
        "id": lic.pk, "username": lic.user.username, "email": lic.user.email, "product": lic.product.title,
        "edition": lic.edition_name, "bundle": lic.bundle.title if lic.bundle else "", "key": lic.key,
        "devices_used": lic.activations.count(), "devices_max": lic.max_devices, "order_id": lic.order_id,
        "expires_at": _iso(lic.visible_expires_at), "auto_renew": lic.auto_renew,
        "subscription_id": lic.subscription_id, "revoked": lic.revoked, "is_active": lic.is_active,
    }


@api("GET")
def licenses(request):
    return _page(request, operations.customer_licenses(request.GET.get("q", ""), request.GET.get("state", "")),
                 _license)


@api("POST")
def license_action(request, pk):
    lic = get_object_or_404(License.objects.select_related("user", "product", "bundle"), pk=pk)
    action = _text(request.data, "action", 10)
    if action not in operations.LICENSE_ACTIONS:
        raise ApiError("invalid_request", _("Неизвестное действие."))
    out = operations.license_action(lic, action)
    write_log(request, AdminLog.Action.LICENSE, f"#{pk}", out.ok, f"{action}: {lic}")
    return _outcome(out, license=_license(lic))


# --- Лицензии DiskForge ---

def _can_view_diskforge(user):
    return (user.has_perm("diskforge_licensing.view_licenseorder")
            or user.has_perm("diskforge_licensing.change_licenseorder"))


def _can_issue(user):
    from django.core.exceptions import PermissionDenied

    try:
        require_operator(user)
    except PermissionDenied:
        return False
    return True


def _require(allowed):
    if not allowed:
        raise ApiError("forbidden", _("Нет прав на лицензии DiskForge."), 403)


def _diskforge_qs():
    return LicenseOrder.objects.select_related("issued_license__created_by", "verified_by")


def _diskforge_pending():
    return LicenseOrder.objects.filter(issued_license__isnull=True).exclude(
        payment_status=LicenseOrder.PaymentStatus.REFUNDED)


def _diskforge(record):
    issued = getattr(record, "issued_license", None)
    order = site_order_for(record)
    corporate = record.edition == "corporate"
    return {
        "id": record.pk, "number": record.external_order_id, "customer": record.customer, "email": record.email,
        "company": record.company, "edition": record.edition, "edition_display": record.get_edition_display(),
        "expires_on": _iso(record.expires_on), "corporate_machines": record.corporate_machines.split(),
        "computers_limit": computers_limit(record) if corporate else None,
        "machine_id": record.machine_id, "lifetime_upgrades": record.lifetime_upgrades,
        "updates_until": _iso(record.updates_until), "features": record.features,
        "amount": str(record.amount) if record.amount is not None else None, "currency": record.currency,
        "payment_reference": record.payment_reference, "payment_status": record.payment_status,
        "payment_status_display": str(record.get_payment_status_display()), "created_at": _iso(record.created_at),
        # Заказ сайта: оператор видит, если деньги по нему не получены или возвращены
        "site_order": {"id": order.pk, "status": order.status, "status_display": str(order.get_status_display()),
                       "provider": order.provider} if order else None,
        "issued": {"id": str(issued.pk), "created_at": _iso(issued.created_at),
                   "created_by": issued.created_by.get_username() if issued.created_by else ""} if issued else None,
    }


@api("GET")
def diskforge_orders(request):
    _require(_can_view_diskforge(request.user))
    qs, state = _diskforge_qs(), request.GET.get("state", "")
    if state == "pending":
        qs = qs.filter(pk__in=_diskforge_pending())
    elif state == "issued":
        qs = qs.filter(issued_license__isnull=False)
    if q := request.GET.get("q", "").strip():
        qs = qs.filter(Q(external_order_id__icontains=q) | Q(customer__icontains=q) | Q(email__icontains=q)
                       | Q(company__icontains=q) | Q(payment_reference__icontains=q))
    return _page(request, qs, _diskforge)


@api("POST")
def diskforge_edit(request, pk):
    """Код оборудования Personal, компьютеры Corporate и номер платежа — до выдачи лицензии."""
    _require(request.user.has_perm("diskforge_licensing.change_licenseorder"))
    record = get_object_or_404(_diskforge_qs(), pk=pk)
    values = {}
    if "machine_id" in request.data:
        raw = _text(request.data, "machine_id", 500)
        if record.edition != "personal":
            raise ApiError("rejected", _("Код оборудования нужен только для Personal."), 409)
        values["machine_id"] = clean_hardware_code(raw)
        if not values["machine_id"]:
            raise ApiError("invalid_request", _("Код оборудования должен состоять из 64 символов 0–9 и a–f."))
    if "corporate_machines" in request.data:
        if record.edition != "corporate":
            raise ApiError("rejected", _("Список компьютеров нужен только для Corporate."), 409)
        codes, wrong = clean_hardware_codes(_text(request.data, "corporate_machines", 20000))
        if wrong or not codes:
            raise ApiError("invalid_request", _("Каждый код оборудования должен состоять из 64 символов 0–9 и a–f."))
        if len(codes) > (limit := computers_limit(record)):
            raise ApiError("invalid_request", _("В лицензию входит компьютеров: %(limit)s, а в списке — %(count)s.") % {
                "limit": limit, "count": len(codes)})
        values["corporate_machines"] = "\n".join(sorted(codes))
    if "payment_reference" in request.data:
        values["payment_reference"] = _text(request.data, "payment_reference", 256)
    if not values:
        raise ApiError("invalid_request", _("Нет изменений."))
    # Условие в самом запросе: лицензию могли выдать одновременно с правкой
    if not LicenseOrder.objects.filter(pk=pk, issued_license__isnull=True).update(updated_at=timezone.now(), **values):
        raise ApiError("rejected", _("Лицензия уже выдана — данные изменить нельзя."), 409)
    write_log(request, AdminLog.Action.DISKFORGE_EDIT, record.external_order_id,
              details=", ".join(f"{k}: {v}" for k, v in values.items()))
    return {"messages": [{"level": "success", "text": _("Сохранено.")}],
            "record": _diskforge(get_object_or_404(_diskforge_qs(), pk=pk))}


@api("POST")
def diskforge_issue(request, pk):
    """Выдача лицензии. Администратор подтверждает (payment_verified), что сам проверил поступление денег."""
    _require(_can_issue(request.user))
    record = get_object_or_404(_diskforge_qs(), pk=pk)
    if request.data.get("payment_verified") is not True:
        raise ApiError("invalid_request", _("Подтвердите, что оплата проверена."))
    number, target = record.external_order_id, AdminLog.Action.DISKFORGE_ISSUE
    try:
        issued, created = confirm_payment_and_issue(pk, actor=request.user)
    except ValidationError as exc:
        text = "; ".join(exc.messages)
        write_log(request, target, number, False, text)
        raise ApiError("rejected", text, 409) from None
    except Exception as exc:
        # Путь к ключу и его содержимое не должны попасть ни в ответ, ни в журнал
        log.error("DiskForge issuance failed: order=%s error_type=%s", pk, type(exc).__name__)
        write_log(request, target, number, False, type(exc).__name__)
        raise ApiError("issue_failed", _("Выдача не выполнена: проверьте на сервере настройки ключа и журнал ошибок. "
                                         "Оплата не отмечена подтверждённой."), 500) from None
    write_log(request, target, number, True, str(issued.pk) if created else f"{issued.pk} (уже выдана)")
    text = _("Лицензия выдана. Письмо покупателю отправляется на %(email)s.") if created \
        else _("Лицензия уже была выдана раньше, повторно она не создаётся.")
    return {"messages": [{"level": "success" if created else "info", "text": text % {"email": record.email}}],
            "record": _diskforge(get_object_or_404(_diskforge_qs(), pk=pk))}


# --- Обращения ---

def _message(m):
    return {"id": m.pk, "name": m.name, "email": m.email, "topic": str(m.get_topic_display()),
            "product": m.product.title if m.product else "", "text": m.message, "created_at": _iso(m.created_at),
            "is_processed": m.is_processed}


@api("GET")
def contact_messages(request):
    qs = ContactMessage.objects.select_related("product")
    if request.GET.get("show") != "all":
        qs = qs.filter(is_processed=False)
    return _page(request, qs, _message)


@api("POST")
def contact_message_update(request, pk):
    msg = get_object_or_404(ContactMessage.objects.select_related("product"), pk=pk)
    processed = request.data.get("is_processed")
    if not isinstance(processed, bool):
        raise ApiError("invalid_request", _("Неверное значение поля «%(name)s».") % {"name": "is_processed"})
    msg.is_processed = processed
    msg.save(update_fields=["is_processed"])
    write_log(request, AdminLog.Action.MESSAGE, f"#{pk}", details="обработано" if processed else "возвращено в работу")
    return {"message": _message(msg)}
