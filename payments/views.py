import functools
import logging

import datetime

from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from catalog.models import Product

from accounts import roles

from core import attribution

from django.utils import timezone
from django.utils.formats import date_format

from . import diskforge, guest, invoices, licensing, pricing
from .guest import buyer_required
from .forms import InvoiceRequestForm
from .models import Invoice, InvoiceSettings, Order
from . import paddle as paddle_settings
from .providers import PaddleProvider, StripeProvider, card_checkout_available, card_provider_name, get_provider


def reverse_url(name, *args):
    from django.urls import reverse

    return reverse(name, args=args)

log = logging.getLogger(__name__)


def _contact_url(product):
    from django.urls import reverse
    from urllib.parse import urlencode

    return reverse("core:contact") + "?" + urlencode({"product": product.pk, "topic": "payment"})


def corporate_url(product, edition=None):
    from django.urls import reverse
    from urllib.parse import urlencode

    params = {"product": product.pk, "topic": "corporate"}
    if edition is not None:
        params["edition"] = edition.pk
    return reverse("core:contact") + "?" + urlencode(params)


def pick_edition(request, product):
    """(издание, ответ-перенаправление). Без изданий у продукта — (None, None).
    Издание приходит полем edition (форма) или ?edition= (ссылка); иначе — издание по умолчанию."""
    if not product.active_editions:
        return None, None
    value = request.POST.get("edition") or request.GET.get("edition")
    edition = product.edition_by_id(value) if value else product.default_edition
    if edition is None:
        if not product.default_edition:
            # Все издания — «по запросу»: только корпоративный заказ
            return None, redirect(corporate_url(product))
        messages.error(request, _("Это издание сейчас нельзя купить — выберите другое."))
        return None, redirect(product.get_absolute_url() + "?buy=1")
    return edition, None


def owns(user, product, edition):
    """Есть ли уже лицензия. Купившему одно издание можно докупить другое; срочную лицензию —
    продлить за 30 дней до окончания. Издание «цена за единицу» можно докупать сколько угодно."""
    if edition is not None and edition.per_unit:
        return False
    if edition is None or not product.is_purchased_by(user):
        owned = product.is_owned_by(user)
    else:
        owned = edition.pk in product.purchased_edition_ids(user)
    if owned:
        lic = product.license_for(user)
        if lic and lic.renewable and lic.bundle_id is None and (edition is None or lic.edition_id in (None, edition.pk)):
            return False
    return owned


def owns_bundle(user, bundle):
    products = list(bundle.products.all())
    return bool(products) and all(p.is_owned_by(user) for p in products)


def bundle_quote(bundle):
    return pricing.Quote(list_price=bundle.price, price=bundle.price)


def _published_bundle(slug):
    from catalog.models import ProductBundle

    return get_object_or_404(ProductBundle, slug=slug, is_published=True)


@buyer_required
@require_POST
def bundle_checkout(request, slug):
    """Покупка набора продуктов картой; без карты — счёт или корпоративный заказ."""
    bundle = _published_bundle(slug)
    if owns_bundle(request.buyer, bundle):
        messages.info(request, _("Все продукты этого набора у вас уже есть."))
        return redirect(bundle)
    options = bundle.payment_options(request.user)
    if not options["card"]:
        if options["invoice"]:
            return redirect("payments:bundle_invoice", bundle.slug)
        return redirect(reverse_url("core:contact") + "?topic=corporate")
    provider = get_provider()
    order = Order.objects.create(
        user=request.buyer, product=None, bundle=bundle, currency=bundle.currency, provider=provider.name,
        **pricing.order_fields(bundle_quote(bundle)),
        **licensing.order_terms(provider.name, bundle=bundle),
        **attribution.order_fields(request),
    )
    guest.remember_order(request, order)
    try:
        return redirect(provider.start_checkout(order, request))
    except Exception:
        log.exception("Не удалось создать платёж для заказа %s", order.pk)
        order.mark(Order.Status.FAILED)
        messages.error(request, _("Не удалось перейти к оплате. Попробуйте позже или свяжитесь с нами."))
        return redirect(bundle)


@login_required
@require_POST
def cancel_subscription(request, pk):
    """Покупатель отменяет автопродление: лицензия действует до конца оплаченного срока."""
    from .models import License

    lic = get_object_or_404(License, pk=pk, user=request.user, auto_renew=True)
    try:
        licensing.cancel_subscription(lic)
    except Exception:
        log.exception("Не удалось отменить подписку %s", lic.subscription_id)
        messages.error(request, _("Не удалось отменить подписку. Напишите нам — мы отменим её вручную."))
        return redirect("accounts:cabinet")
    lic.refresh_from_db()
    messages.success(request, _("Автопродление отменено. Лицензия действует до %(date)s.") % {
        "date": date_format(timezone.localtime(lic.expires_at), "DATE_FORMAT") if lic.expires_at else "—"})
    return redirect("accounts:cabinet")


def _with_edition(url, edition):
    return f"{url}?edition={edition.pk}" if edition is not None else url


@buyer_required
@require_POST
def checkout(request, slug):
    product = get_object_or_404(Product, slug=slug, is_published=True)
    edition, response = pick_edition(request, product)
    if response:
        return response
    if owns(request.buyer, product, edition):
        if edition is not None:
            messages.info(request, _("Издание %(name)s у вас уже есть.") % {"name": edition.loc_name})
        return redirect(product)

    options = product.payment_options(request.user)
    if not options["card"]:
        # Карта выключена для продукта или не настроена (например, нет ключей Paddle) — предлагаем
        # счёт или связь с производителем, а не ошибку 500
        if product.pay_card and not card_checkout_available(request.user):
            log.error("Оплата картой недоступна: %s не настроен или работает в тестовом режиме", card_provider_name())
        if options["invoice"]:
            return redirect(_with_edition(reverse_url("payments:invoice_request", product.slug), edition))
        if options["contact"]:
            return redirect(_contact_url(product))
        messages.error(request, _("Оплата временно недоступна. Напишите нам — мы поможем с покупкой."))
        return redirect(product)
    provider = get_provider()
    if "promo" in request.POST:
        pricing.remember_promo(request, request.POST["promo"])
    diskforge.remember_hardware_code(request, product)
    order = Order.objects.create(
        user=request.buyer,
        product=product,
        hardware_code=diskforge.hardware_code_for_order(request, product),
        currency=product.currency,
        provider=provider.name,
        **pricing.order_fields(pricing.quote(product, request, edition=edition), pricing.quantity_for(request, edition)),
        **licensing.order_terms(provider.name, product, edition),
        **attribution.order_fields(request),
    )
    guest.remember_order(request, order)
    try:
        return redirect(provider.start_checkout(order, request))
    except Exception:
        log.exception("Не удалось создать платёж для заказа %s", order.pk)
        order.mark(Order.Status.FAILED)
        messages.error(request, _("Не удалось перейти к оплате. Попробуйте позже или свяжитесь с нами."))
        return redirect(product)


def _own_order(request, pk):
    """Заказ покупателя; гость видит только заказы, оформленные в его сессии."""
    order = get_object_or_404(Order.objects.select_related("product", "bundle", "user"), pk=pk)
    if not guest.can_see_order(request, order):
        if not request.user.is_authenticated:
            raise _LoginNeeded
        raise Http404
    return order


class _LoginNeeded(Exception):
    pass


def order_access(view):
    """Страницы заказа: покупатель или гость, оформивший заказ в этой сессии; иначе — вход."""
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except _LoginNeeded:
            return redirect_to_login(request.get_full_path())
    return wrapper


@order_access
def result(request, pk):
    order = _own_order(request, pk)
    if order.provider == "invoice":
        return redirect("payments:invoice", pk)
    if order.status == Order.Status.PENDING:
        try:
            get_provider(order.provider).sync(order)
        except Exception:
            # Статус всё равно придёт через webhook
            log.exception("Не удалось проверить статус заказа %s", order.pk)
        if request.GET.get("cancelled"):
            order.mark(Order.Status.CANCELLED)
    return render(request, "payments/result.html", {"order": order, "guest": not request.user.is_authenticated})


@buyer_required
def invoice_request(request, slug):
    """Клиент запрашивает счёт на компанию: указывает реквизиты, получает счёт для оплаты через Payoneer."""
    product = get_object_or_404(Product, slug=slug, is_published=True)
    edition, response = pick_edition(request, product)
    if response:
        return response
    if owns(request.buyer, product, edition):
        return redirect(product)
    if not product.pay_invoice:
        raise Http404
    return _invoice_flow(request, product, edition=edition, quote=pricing.quote(product, request, edition=edition))


@buyer_required
def bundle_invoice(request, slug):
    bundle = _published_bundle(slug)
    if owns_bundle(request.buyer, bundle):
        return redirect(bundle)
    return _invoice_flow(request, bundle=bundle, quote=bundle_quote(bundle))


def _invoice_flow(request, product=None, edition=None, bundle=None, quote=None):
    """Реквизиты плательщика → заказ со счётом (продукт или набор)."""
    item = bundle or product
    seller = InvoiceSettings.load()
    if not (seller.enabled and seller.can_pay(item.currency)):
        raise Http404
    buyer = request.buyer
    existing = (Order.objects.filter(user=buyer, product=product, bundle=bundle, edition=edition,
                                     provider="invoice", status=Order.Status.PENDING, invoice__isnull=False).first())
    quantity = pricing.quantity_for(request, edition)
    if existing and guest.can_see_order(request, existing) and not (edition and edition.per_unit):
        messages.info(request, _("По этому продукту у вас уже есть неоплаченный счёт."))
        return redirect("payments:invoice", existing.pk)

    is_guest = buyer != request.user
    # Гостю не показываем реквизиты из прошлых счетов владельца e-mail
    last = None if is_guest else (Invoice.objects.filter(order__user=buyer).select_related("order")
                                  .order_by("-order__created_at").first())
    initial = {"email": buyer.email, "company_name": "" if is_guest else buyer.get_full_name()}
    if last:
        initial.update(company_name=last.company_name, tax_id=last.tax_id, country=last.country,
                       address=last.address, email=last.email)
    form = InvoiceRequestForm(request.POST or None, initial=initial)
    if request.method == "POST" and product is not None:
        diskforge.remember_hardware_code(request, product)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            order = Order.objects.create(user=buyer, product=product, bundle=bundle, currency=item.currency,
                                         hardware_code=diskforge.hardware_code_for_order(request, product),
                                         provider="invoice", **pricing.order_fields(quote, quantity),
                                         **licensing.order_terms("invoice", product, edition, bundle),
                                         **attribution.order_fields(request))
            invoice = form.save(commit=False)
            invoice.order = order
            invoice.language = get_language() or settings.FALLBACK_LANGUAGE
            invoice.due_date = order.created_at.date() + datetime.timedelta(days=seller.due_days)
            invoice.save()
        guest.remember_order(request, order)
        invoices.notify_created(request, invoice)
        messages.success(request, _("Счёт %(number)s создан и отправлен на %(email)s.") % {
            "number": invoice.number, "email": invoice.email})
        return redirect(invoice)
    title = bundle.loc_title if bundle else f"{product.title} {edition.loc_name}" if edition else product.title
    return render(request, "payments/invoice_request.html", {
        "form": form, "item": item, "item_title": title, "seller": seller, "quote": quote,
        "ask_hardware_code": product is not None and diskforge.product_wants_code(product),
        "term": licensing.order_terms("invoice", product, edition, bundle)["term"],
        "per_unit": bool(edition and edition.per_unit), "quantity": quantity, "max_quantity": pricing.max_quantity(edition),
        "total": quote.price * quantity if quote else None,
        "hardware_code": diskforge.hardware_code_for_order(request, product)})


def _invoice_order(request, pk):
    order = get_object_or_404(Order.objects.select_related("product", "user", "invoice"), pk=pk, provider="invoice")
    if not guest.can_see_order(request, order) and not roles.is_admin(request.user):
        if not request.user.is_authenticated:
            raise _LoginNeeded
        raise Http404
    if not hasattr(order, "invoice"):
        raise Http404
    return order


@order_access
def invoice_detail(request, pk):
    """Счёт для печати / сохранения в PDF."""
    order = _invoice_order(request, pk)
    seller = InvoiceSettings.load()
    return render(request, "payments/invoice.html", {
        "order": order, "invoice": order.invoice, "seller": seller,
        "bank_details": seller.bank_details_for(order.currency),
    })


@order_access
@require_POST
def invoice_cancel(request, pk):
    order = _invoice_order(request, pk)
    if guest.can_see_order(request, order) and order.status == Order.Status.PENDING:
        order.mark(Order.Status.CANCELLED)
        messages.info(request, _("Счёт отменён."))
    return redirect("payments:invoice", pk)


@order_access
def demo_checkout(request, pk):
    order = _own_order(request, pk)
    if order.provider != "demo":
        raise Http404
    get_provider("demo")  # запрещено при DEBUG=False
    if order.status != Order.Status.PENDING:
        return redirect(order)
    if request.method == "POST":
        if request.POST.get("action") == "pay":
            order.mark_paid(f"demo-{order.pk}")
        else:
            order.mark(Order.Status.CANCELLED)
        return redirect(order)
    return render(request, "payments/demo_checkout.html", {"order": order})


@order_access
def paddle_checkout(request, pk):
    """Страница с оверлеем Paddle.js. Должна быть указана в Paddle как Default payment link."""
    order = _own_order(request, pk)
    if order.provider != "paddle" or not order.provider_payment_id:
        raise Http404
    if order.status != Order.Status.PENDING:
        return redirect(order)
    result_url = request.build_absolute_uri(order.get_absolute_url())
    config = paddle_settings.active_config()
    return render(request, "payments/paddle_checkout.html", {
        "order": order,
        "paddle": {
            "token": config.client_token,
            "sandbox": config.sandbox,
            "transactionId": order.provider_payment_id,
            "email": order.user.email,
            "locale": get_language() if get_language() in {"en", "ru"} else None,
            "successUrl": result_url,
            "cancelUrl": f"{result_url}?cancelled=1",
        },
    })


def paddle_payment_link(request):
    """Default payment link для Paddle: Paddle добавляет к нему ?_ptxn=<transaction id>."""
    order = get_object_or_404(Order, provider="paddle", provider_payment_id=request.GET.get("_ptxn", ""))
    if not guest.can_see_order(request, order):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        raise Http404
    return redirect("payments:paddle_checkout", order.pk)


@login_required
def order_list(request):
    """Старый адрес «Мои покупки» — теперь история покупок в личном кабинете."""
    return redirect("accounts:orders")


@csrf_exempt
@require_POST
def stripe_webhook(request):
    provider = get_provider("stripe")
    try:
        event = provider.parse_webhook(request.body, request.headers.get("Stripe-Signature", ""))
    except Exception:
        return HttpResponseBadRequest("invalid signature")

    if event["type"] in {
        "checkout.session.completed",
        "checkout.session.async_payment_succeeded",
        "checkout.session.async_payment_failed",
        "checkout.session.expired",
    }:
        session = event["data"]["object"]
        order_id = (session.get("metadata") or {}).get("order_id")
        order = Order.objects.filter(pk=order_id, provider="stripe").first()
        if order:
            if event["type"] == "checkout.session.async_payment_failed":
                order.mark(Order.Status.FAILED)
            else:
                StripeProvider.apply_session(order, session)
    return HttpResponse(status=200)


@csrf_exempt
@require_POST
def paddle_webhook(request):
    try:
        event = PaddleProvider.parse_webhook(request.body, request.headers.get("Paddle-Signature", ""))
    except ValueError:
        return HttpResponseBadRequest("invalid signature")

    event_type = event.get("event_type", "")
    data = event.get("data") or {}
    if (event_type in {"transaction.completed", "transaction.paid"} and data.get("origin") == "subscription_recurring"
            and data.get("subscription_id") and data.get("status") in PaddleProvider.PAID_STATUSES):
        # Очередное списание по подписке — продлеваем лицензии
        amount, currency = PaddleProvider.renewal_amount(data)
        licensing.renew_subscription("paddle", data["subscription_id"], data["id"], amount, currency)
    elif event_type == "subscription.canceled" or (
            event_type == "subscription.updated" and (data.get("scheduled_change") or {}).get("action") == "cancel"):
        licensing.stop_auto_renew("paddle", data.get("id") or "-")
    elif event_type.startswith("transaction."):
        order_id = (data.get("custom_data") or {}).get("order_id")
        order = Order.objects.filter(pk=order_id, provider="paddle").first()
        if order:
            # Неудачная попытка (payment_failed) заказ не отменяет — покупатель может повторить оплату
            PaddleProvider.apply_transaction(order, data)
    elif event_type.startswith("adjustment."):
        order = Order.objects.filter(provider="paddle", provider_payment_id=data.get("transaction_id") or "-").first()
        if order:
            PaddleProvider.apply_adjustment(order, data)
        else:
            log.warning("Paddle %s для неизвестной транзакции %s", event_type, data.get("transaction_id"))
    return HttpResponse(status=200)


PROMO_TRIES_PER_IP = 30
PROMO_WINDOW = 600


@require_POST
def apply_promo(request, slug):
    """Проверяет промокод и запоминает его в сессии. JSON для окна оплаты, без JS — возврат на страницу."""
    from django.core.cache import cache
    from django.http import JsonResponse
    from django.template.defaultfilters import floatformat

    from core.utils import client_ip

    product = get_object_or_404(Product, slug=slug, is_published=True)
    key = f"promo:ip:{client_ip(request)}"
    cache.add(key, 0, PROMO_WINDOW)
    try:
        tries = cache.incr(key)
    except ValueError:
        cache.set(key, 1, PROMO_WINDOW)
        tries = 1
    code = request.POST.get("promo", "")
    edition = product.edition_by_id(request.POST.get("edition")) or product.default_edition
    if tries > PROMO_TRIES_PER_IP:
        code, error = "", _("Слишком много попыток. Попробуйте позже.")
        q = pricing.quote(product, code=code, edition=edition)
    else:
        q = pricing.quote(product, code=code, edition=edition)
        error = q.promo_error
        if code.strip() and not error and q.promo is None:
            error = _("Скидка распродажи больше — применена она.")
        if not error or not code.strip():
            pricing.remember_promo(request, code if q.promo else "")
    data = {"ok": not error, "message": error or (_("Промокод применён: скидка %(p)s%%.") % {"p": q.percent} if q.promo else ""),
            "price": floatformat(q.price, -2), "list_price": floatformat(q.list_price, -2), "percent": q.percent,
            "currency": product.currency,
            # Цены всех изданий с той же скидкой — для выбора издания в окне оплаты
            "editions": {str(e.pk): {"price": floatformat(eq.price, -2), "list_price": floatformat(eq.list_price, -2)}
                         for e, eq in pricing.edition_quotes(product, code=code if not error else "") if eq}}
    if request.headers.get("Accept", "").startswith("application/json"):
        return JsonResponse(data)
    (messages.success if data["ok"] else messages.error)(request, data["message"] or _("Промокод убран."))
    return redirect(product.get_absolute_url() + "?buy=1")
