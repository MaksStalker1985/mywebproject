"""Покупка без предварительной регистрации.

Посетитель в окне оплаты указывает только e-mail и принимает условия. Если такого адреса ещё нет,
создаётся учётная запись без пароля, посетитель входит в неё и сразу переходит к оплате, а на e-mail
приходит ссылка, чтобы задать пароль (как при сбросе пароля). Если адрес уже зарегистрирован, мы не
входим в чужую учётную запись, а просим войти обычным способом.

Это не опаснее обычной регистрации: она тоже не подтверждает e-mail. Частота ограничена по IP.
"""
import logging
import re

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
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
    if request.user.is_authenticated:
        return redirect(product)
    form = GuestBuyForm(request.POST)
    if not form.is_valid():
        if form.errors.get("accept_terms"):
            messages.error(request, _("Для покупки нужно принять условия использования."))
        else:
            messages.error(request, _("Укажите корректный e-mail."))
        return redirect(product)

    email = form.cleaned_data["email"].strip().lower()
    if User.objects.filter(email__iexact=email).exists():
        messages.info(request, _("Этот e-mail уже зарегистрирован — войдите, чтобы продолжить покупку."))
        return redirect(reverse("accounts:login") + "?" + urlencode({"next": product.get_absolute_url()}))

    key = f"guestbuy:ip:{client_ip(request)}"
    cache.add(key, 0, GUEST_WINDOW)
    try:
        count = cache.incr(key)
    except ValueError:
        cache.set(key, 1, GUEST_WINDOW)
        count = 1
    if count > GUEST_LIMIT_PER_IP:
        messages.error(request, _("Слишком много попыток. Попробуйте через час или зарегистрируйтесь."))
        return redirect(product)

    from . import pricing

    pricing.remember_promo(request, request.POST.get("promo", ""))
    method = form.cleaned_data["method"]
    options = product.payment_options()
    if not options[method] and not (method == "card" and options["invoice"]):
        messages.error(request, _("Оплата временно недоступна. Напишите нам — мы поможем с покупкой."))
        return redirect(product)

    user = User(username=_username_for(email), email=email)
    user.set_unusable_password()
    user.save()
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    _send_welcome(request, user)
    messages.success(request, _("Учётная запись создана — ссылка, чтобы задать пароль, отправлена на %(email)s.")
                     % {"email": email})

    if method == "invoice" or not options["card"]:
        url = reverse("payments:invoice_request", args=[product.slug])
        edition = product.edition_by_id(request.POST.get("edition"))
        return redirect(f"{url}?edition={edition.pk}" if edition else url)
    from .views import checkout

    return checkout(request, slug)
