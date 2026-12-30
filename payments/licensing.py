"""Лицензии: выдача при оплате, продление подписки, отзыв при возврате.

Доступ к скачиванию платного продукта даёт действующая лицензия (payments.models.License), а не сам заказ:
у срочной лицензии есть дата окончания, подписка с автопродлением продлевается при каждом списании.
"""
import datetime
import logging

from django.db import transaction
from django.utils import timezone

log = logging.getLogger(__name__)

# Подписка: списание и уведомление платёжной системы приходят не мгновенно — доступ не закрываем
# ещё несколько дней после даты продления
GRACE = datetime.timedelta(days=3)
# Срочную лицензию без автопродления можно продлить заранее
RENEW_WINDOW = datetime.timedelta(days=30)
# Платёжные системы, через которые работает автопродление
RECURRING_PROVIDERS = {"paddle", "demo"}


def term_for(product=None, edition=None, bundle=None):
    if bundle is not None:
        return bundle.license_term_obj
    if edition is not None:
        return edition.term
    return product.license_term if product is not None else None


def order_terms(provider, product=None, edition=None, bundle=None):
    """Поля заказа о сроке: срок и признак подписки (автопродление — только для оплаты картой)."""
    term = term_for(product, edition, bundle)
    recurring = bool(term and term.auto_renew and not term.is_perpetual and provider in RECURRING_PROVIDERS)
    return {"term": term, "recurring": recurring}


def _seats(order, product):
    """Лимит устройств: из типа подписки или продукта; у нескольких мест — на все места (без лимита — без лимита)."""
    from .models import License

    edition = _bundle_edition(order, product) if order.bundle_id else order.edition
    limit = License.devices_limit_for(product, edition)
    if order.quantity > 1 and limit:
        return limit * order.quantity
    return limit


def _end(term, start, recurring):
    end = term.end_from(start) if term else None
    if end and recurring:
        end += GRACE
    return end


def grant(order):
    """Выдаёт лицензии по оплаченному заказу (идемпотентно). Продление подписки — extend()."""
    from .models import License

    if order.renews_id:
        extend(order.renews, order)
        return
    products = list(order.bundle.products.all()) if order.bundle_id else [order.product]
    term = order.term
    now = order.paid_at or timezone.now()
    with transaction.atomic():
        for product in products:
            start = now
            if term and not term.is_perpetual and not order.recurring:
                # Продление срочной лицензии заранее: новый срок начинается после окончания прежнего
                current = (License.objects.active().filter(user=order.user, product=product, auto_renew=False,
                                                           edition=order.edition if not order.bundle_id else None,
                                                           expires_at__isnull=False)
                           .order_by("-expires_at").first())
                if current:
                    start = max(start, current.expires_at)
            License.objects.get_or_create(order=order, product=product, defaults={
                "user": order.user,
                "edition": _bundle_edition(order, product) if order.bundle_id else order.edition,
                "edition_name": order.edition_name,
                "bundle": order.bundle,
                "term_name": term.name if term else "",
                "starts_at": start,
                "expires_at": _end(term, start, order.recurring),
                "max_devices": _seats(order, product),
                "auto_renew": order.recurring,
                "provider": order.provider,
                "subscription_id": order.subscription_id,
            })


def _bundle_edition(order, product):
    """Издание продукта того же типа подписки, что и у набора (если есть)."""
    t = order.bundle.subscription_type_id
    return product.editions.filter(subscription_type_id=t).first() if t else None


def extend(license_, order):
    """Очередное списание подписки: срок всех лицензий этой подписки продлевается на период."""
    from . import diskforge
    from .models import License

    term = order.term
    if term is None or term.is_perpetual:
        return
    licenses = License.objects.filter(subscription_id=license_.subscription_id, user=license_.user) \
        if license_.subscription_id else License.objects.filter(pk=license_.pk)
    now = timezone.now()
    for lic in licenses:
        period_start = max(now, (lic.expires_at - GRACE) if lic.expires_at else now)
        lic.expires_at = term.end_from(period_start) + GRACE
        lic.revoked = False
        lic.save(update_fields=["expires_at", "revoked"])
        diskforge.on_license_extended(lic, order)


def revoke(order):
    from .models import License

    if order.renews_id:
        # Возврат за продление — срок откатывается на один период
        term = order.term
        for lic in License.objects.filter(subscription_id=order.renews.subscription_id or "-", user=order.user) \
                or [order.renews]:
            if term and lic.expires_at:
                lic.expires_at = _rewind(term, lic.expires_at)
                lic.save(update_fields=["expires_at"])
        return
    License.objects.filter(order=order).update(revoked=True)


def _rewind(term, end):
    from catalog.models import _add_period

    if term.period == "day":
        return end - datetime.timedelta(days=term.period_count)
    months = term.period_count * (12 if term.period == "year" else 1)
    return _add_period(end, "month", -months) if months else end


def restore(order):
    from .models import License

    if order.renews_id:
        extend(order.renews, order)
        return
    License.objects.filter(order=order).update(revoked=False)


def renew_subscription(provider, subscription_id, payment_id, amount, currency):
    """Очередное списание по подписке: заказ-продление (для отчётов и возвратов) и продление лицензий.
    Идемпотентно по ID платежа. Возвращает заказ или None, если подписка неизвестна."""
    from core.language import email_language

    from .models import License, Order

    existing = Order.objects.filter(provider=provider, provider_payment_id=payment_id).first()
    if existing:
        return existing
    lic = License.objects.filter(provider=provider, subscription_id=subscription_id).select_related("order").first()
    if lic is None or lic.order is None:
        log.warning("Списание по неизвестной подписке %s (%s)", subscription_id, provider)
        return None
    first = lic.order
    order = Order.objects.create(
        user=first.user, product=first.product, bundle=first.bundle, edition=first.edition,
        edition_name=first.edition_name, term=first.term, recurring=True, subscription_id=subscription_id,
        amount=amount, currency=currency, list_price=amount, provider=provider, provider_payment_id=payment_id,
        status=Order.Status.PAID, paid_at=timezone.now(), renews=lic,
        # Заказ создаёт уведомление платёжной системы: язык покупателя известен только из первого заказа
        # (по последнему заказу выбирается язык письма при перевыпуске лицензии DiskForge)
        language=email_language(first.language),
    )  # срок продлевается при сохранении оплаченного заказа (payments.models._grant_licenses)
    return order


def stop_auto_renew(provider, subscription_id):
    """Подписка отменена: лицензии действуют до конца оплаченного срока и больше не продлеваются."""
    from django.db.models import F

    from .models import License

    # Льготные дни нужны только подписке, которая ещё будет списываться
    return (License.objects.filter(provider=provider, subscription_id=subscription_id, auto_renew=True)
            .exclude(expires_at__isnull=True).update(auto_renew=False, expires_at=F("expires_at") - GRACE))


def cancel_subscription(license_):
    """Отмена автопродления покупателем: платёжная система больше не списывает деньги."""
    from .providers import get_provider

    if license_.subscription_id and license_.provider != "demo":
        get_provider(license_.provider).cancel_subscription(license_.subscription_id)
    stop_auto_renew(license_.provider, license_.subscription_id)
