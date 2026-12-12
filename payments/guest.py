"""Покупка без предварительной регистрации.

Посетитель в окне оплаты указывает только e-mail и принимает условия. Если такого адреса ещё нет,
создаётся учётная запись без пароля, посетитель входит в неё и сразу переходит к оплате, а на e-mail
приходит ссылка, чтобы задать пароль (как при сбросе пароля).

Если адрес уже зарегистрирован, в чужую учётную запись мы не входим: посетитель («гость-покупатель»)
может только оформить и оплатить заказ на этот e-mail и видеть заказы, созданные в его сессии. Лицензия
и письмо со ссылкой на скачивание приходят владельцу адреса. После оплаты любым способом покупатель
получает письмо о покупке (payments.receipts).

Это не опаснее обычной регистрации: она тоже не подтверждает e-mail. Частота ограничена по IP.
"""
import functools
import logging
import re
import time

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.views import redirect_to_login
from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.core.cache import cache
from django.core.mail import send_mail
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlencode, urlsafe_base64_encode
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from catalog.models import Product
from core.utils import client_ip


log = logging.getLogger(__name__)

GUEST_LIMIT_PER_IP = 5
GUEST_WINDOW = 3600
# Сколько гость-покупатель может оформлять заказ на зарегистрированный e-mail без входа
GUEST_BUYER_SECONDS = 2 * 3600
_BUYER_KEY = "guest_buyer"
_ORDERS_KEY = "guest_orders"


def buyer(request):
    """Кто покупает: вошедший пользователь или учётная запись, на e-mail которой гость оформляет заказ."""
    if request.user.is_authenticated:
        return request.user
    data = request.session.get(_BUYER_KEY) or {}
    if data.get("until", 0) < time.time():
        return None
    return User.objects.filter(pk=data.get("id"), is_active=True).first()


def is_guest_buyer(request):
    return not request.user.is_authenticated and buyer(request) is not None


def buyer_required(view):
    """Как login_required, но пропускает гостя-покупателя; кладёт покупателя в request.buyer."""
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        request.buyer = buyer(request)
        if request.buyer is None:
            return redirect_to_login(request.get_full_path())
        return view(request, *args, **kwargs)
    return wrapper


def remember_order(request, order):
    if not request.user.is_authenticated:
        ids = request.session.get(_ORDERS_KEY, [])
        request.session[_ORDERS_KEY] = (ids + [order.pk])[-20:]


def can_see_order(request, order):
    if request.user.is_authenticated:
        return order.user_id == request.user.pk
    return order.pk in request.session.get(_ORDERS_KEY, [])


class GuestBuyForm(forms.Form):
    email = forms.EmailField(max_length=254)
    accept_terms = forms.BooleanField()
    method = forms.ChoiceField(choices=[("card", "card"), ("invoice", "invoice")])


def _username_for(email):
    base = re.sub(r"[^\w.@+-]", "", email.split("@", 1)[0])[:30] or "user"
    name, n = base, 1
    while User.objects.filter(username__iexact=name).exists():
        n += 1
        name = f"{base}{n}"
    return name


def _send_welcome(request, user):
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    link = request.build_absolute_uri(reverse("accounts:password_reset_confirm", args=[uid, token]))
    body = _(
        "Здравствуйте!\n\n"
        "Для вас создана учётная запись на TechVault, чтобы оформить покупку.\n"
        "Логин: %(username)s\n\n"
        "Задайте пароль по ссылке — с ним вы сможете входить и скачивать купленное в любой момент:\n"
        "%(link)s\n\n"
        "Если вы не оформляли покупку, просто проигнорируйте это письмо.\n\n"
        "— TechVault"
    ) % {"username": user.username, "link": link}
    try:
        send_mail(_("Ваша учётная запись TechVault"), body, settings.DEFAULT_FROM_EMAIL, [user.email])
    except Exception:
        log.exception("Не удалось отправить письмо новой учётной записи %s", user.pk)


@require_POST
def guest_checkout(request, slug):
    product = get_object_or_404(Product, slug=slug, is_published=True)
    from .views import checkout, owns

    edition = product.edition_by_id(request.POST.get("edition"))
    invoice_url = reverse("payments:invoice_request", args=[product.slug])
    return _guest(request, product, product.payment_options(), owned=lambda u: owns(u, product, edition),
                  card=lambda: checkout(request, slug),
                  invoice_url=f"{invoice_url}?edition={edition.pk}" if edition else invoice_url)


@require_POST
def guest_bundle_checkout(request, slug):
    from .views import _published_bundle, bundle_checkout, owns_bundle

    bundle = _published_bundle(slug)
    return _guest(request, bundle, bundle.payment_options(), owned=lambda u: owns_bundle(u, bundle),
                  card=lambda: bundle_checkout(request, slug),
                  invoice_url=reverse("payments:bundle_invoice", args=[bundle.slug]))


def _guest(request, item, options, owned, card, invoice_url):
    """Общий путь покупки без входа: товар — продукт или набор продуктов."""
    back = item.get_absolute_url()
    if request.user.is_authenticated:
        return redirect(back)
    form = GuestBuyForm(request.POST)
    if not form.is_valid():
        if form.errors.get("accept_terms"):
            messages.error(request, _("Для покупки нужно принять условия использования."))
        else:
            messages.error(request, _("Укажите корректный e-mail."))
        return redirect(back)

    key = f"guestbuy:ip:{client_ip(request)}"
    cache.add(key, 0, GUEST_WINDOW)
    try:
        count = cache.incr(key)
    except ValueError:
        cache.set(key, 1, GUEST_WINDOW)
        count = 1
    if count > GUEST_LIMIT_PER_IP:
        messages.error(request, _("Слишком много попыток. Попробуйте через час или зарегистрируйтесь."))
        return redirect(back)

    method = form.cleaned_data["method"]
    if not options[method] and not (method == "card" and options["invoice"]):
        messages.error(request, _("Оплата временно недоступна. Напишите нам — мы поможем с покупкой."))
        return redirect(back)
    from . import diskforge, pricing

    pricing.remember_promo(request, request.POST.get("promo", ""))
    if hasattr(item, "active_editions"):
        diskforge.remember_hardware_code(request, item)
    email = form.cleaned_data["email"].strip().lower()
    existing = User.objects.filter(email__iexact=email, is_active=True).order_by("pk").first()
    if existing is not None:
        if owned(existing):
            messages.info(request, _("Этот e-mail уже зарегистрирован — войдите, чтобы продолжить покупку."))
            return redirect(reverse("accounts:login") + "?" + urlencode({"next": back}))
        # В чужую учётную запись не входим: гость только оформляет и оплачивает заказ на этот e-mail
        request.session[_BUYER_KEY] = {"id": existing.pk, "until": time.time() + GUEST_BUYER_SECONDS}
        messages.info(request, _("Этот e-mail уже зарегистрирован: покупка добавится в его учётную запись, "
                                 "а письмо со ссылкой на скачивание придёт на %(email)s.") % {"email": email})
    else:
        user = User(username=_username_for(email), email=email)
        user.set_unusable_password()
        user.save()
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        _send_welcome(request, user)
        messages.success(request, _("Учётная запись создана — ссылка, чтобы задать пароль, отправлена на %(email)s.")
                         % {"email": email})

    if method == "invoice" or not options["card"]:
        qty = request.POST.get("quantity", "")
        if qty.isdigit() and int(qty) > 1:
            invoice_url += ("&" if "?" in invoice_url else "?") + f"quantity={int(qty)}"
        return redirect(invoice_url)
    return card()
