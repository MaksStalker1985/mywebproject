"""Цена с учётом распродажи и промокода.

Скидки не суммируются: действует большая из двух (распродажа или промокод).
Промокод приходит из окна оплаты или из ссылки ?promo=КОД и хранится в сессии посетителя.
"""
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _

SESSION_KEY = "promo_code"


@dataclass
class Quote:
    list_price: Decimal
    price: Decimal
    percent: int = 0
    sale: object = None
    promo: object = None
    promo_code: str = ""
    promo_error: str = ""
    edition: object = None

    @property
    def discounted(self):
        return self.percent > 0

    @property
    def ends_at(self):
        """Окончание скидки, если она от распродажи (для таймера и schema.org)."""
        return self.sale.ends_at if self.sale is not None and self.promo is None else None


def _applies(qs, product):
    return qs.filter(Q(all_products=True) | Q(products=product)).distinct()


def active_sale(product):
    """Самая выгодная идущая распродажа на продукт или None (кеш на объекте продукта)."""
    if not hasattr(product, "_active_sale"):
        from .models import Sale

        sale = None
        if not product.is_free:
            now = timezone.now()
            sale = (_applies(Sale.objects.filter(is_active=True, starts_at__lte=now, ends_at__gt=now), product)
                    .order_by("-percent", "ends_at").first())
        product._active_sale = sale
    return product._active_sale


def find_promo(code, product):
    """(промокод, текст ошибки). Ошибка — пустая строка, если код подходит."""
    from .models import PromoCode

    code = (code or "").strip().upper()
    if not code:
        return None, ""
    promo = PromoCode.objects.filter(code=code, is_active=True).first()
    now = timezone.now()
    if promo is None or (promo.starts_at and promo.starts_at > now):
        return None, _("Промокод не найден.")
    if promo.ends_at and promo.ends_at <= now:
        return None, _("Срок действия промокода закончился.")
    if promo.max_uses and promo.uses >= promo.max_uses:
        return None, _("Промокод больше не действует.")
    if not _applies(PromoCode.objects.filter(pk=promo.pk), product).exists():
        return None, _("Промокод не действует для этого продукта.")
    return promo, ""


def _discounted(price, percent):
    return (price * (100 - percent) / Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def quote(product, request=None, code=None, edition=None):
    """Итоговая цена продукта (или его издания) для посетителя."""
    list_price = edition.price if edition is not None and edition.price is not None else product.price
    if code is None and request is not None:
        code = request.session.get(SESSION_KEY, "")
    result = Quote(list_price=list_price, price=list_price, edition=edition)
    if product.is_free:
        return result
    sale = active_sale(product)
    promo, error = find_promo(code, product)
    result.promo_code, result.promo_error = (code or "").strip().upper(), error
    best_sale = sale.percent if sale else 0
    best_promo = promo.percent if promo else 0
    if best_promo > best_sale:
        result.percent, result.promo = best_promo, promo
    elif best_sale:
        result.percent = best_sale
    result.sale = sale
    if result.percent:
        result.price = _discounted(list_price, result.percent)
    return result


MAX_QUANTITY = 100


def max_quantity(edition):
    """Corporate DiskForge — один ключ не больше чем на 64 компьютера."""
    from .diskforge import MAX_COMPUTERS

    return MAX_COMPUTERS if edition is not None and edition.diskforge_edition == "corporate" else MAX_QUANTITY


def quantity_for(request, edition):
    """Количество единиц из формы (POST или ссылки) — только у издания «цена за единицу»."""
    if edition is None or not edition.per_unit:
        return 1
    raw = request.POST.get("quantity") or request.GET.get("quantity") or "1"
    try:
        return max(1, min(max_quantity(edition), int(raw)))
    except (TypeError, ValueError):
        return 1


def order_fields(q, quantity=1):
    """Поля заказа по расчёту цены; у нескольких единиц сумма и цена без скидки — за все."""
    return {"amount": q.price * quantity, "list_price": q.list_price * quantity, "quantity": quantity,
            "discount_percent": q.percent, "promo_code": q.promo,
            "edition": q.edition, "edition_name": q.edition.display_name if q.edition else ""}


def edition_quotes(product, request=None, code=None):
    """[(издание, расчёт цены)] для всех изданий в продаже; у «цены по запросу» расчёта нет (None)."""
    return [(e, quote(product, request, code, e) if e.price is not None else None) for e in product.active_editions]


def remember_promo(request, code):
    code = (code or "").strip().upper()[:32]
    if code:
        request.session[SESSION_KEY] = code
    else:
        request.session.pop(SESSION_KEY, None)
