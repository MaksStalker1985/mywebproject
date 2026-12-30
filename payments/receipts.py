"""Письмо о покупке и ссылка на скачивание по e-mail.

После оплаты покупатель получает письмо на e-mail учётной записи: что куплено, срок лицензии, ссылки на
скачивание и — если пароль ещё не задан (покупка без регистрации) — ссылку, чтобы его задать. Ссылка на
скачивание подписана и работает без входа на сайт SIGNED_DOWNLOAD_DAYS дней, пока лицензия действует.
"""
import logging

from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.core import signing
from django.core.mail import EmailMessage
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from core.language import email_language

log = logging.getLogger(__name__)

SIGNED_DOWNLOAD_DAYS = 30
_SALT = "payments.license-download"


def download_token(license_):
    return signing.dumps({"l": license_.pk, "u": license_.user_id}, salt=_SALT, compress=True)


def _absolute(path):
    return settings.SITE_URL + path


def download_links(license_):
    """[(подпись, url)] — по ссылке на каждую сборку под ОС, иначе одна ссылка на основной файл."""
    product = license_.product
    token = download_token(license_)
    url = reverse("payments:license_download", args=[token])
    builds = list(product.os_builds) if product.os_builds else []
    if product.file or not builds:
        return [(product.title, _absolute(url))] if product.has_downloads else []
    return [(f"{product.title} — {b.get_os_display()}", _absolute(f"{url}?os={b.os}")) for b in builds]


def _term_name(license_, order):
    """Срок на языке письма; если срок в Панели переименовали — как был при покупке."""
    term = order.term
    return term.loc_name if term and term.name == license_.term_name else license_.term_name


def send_purchase_email(order_pk):
    from .models import License, Order

    order = Order.objects.select_related("user", "product", "bundle", "term").filter(pk=order_pk).first()
    if order is None or order.status != Order.Status.PAID or order.receipt_sent_at or not order.user.email:
        return False
    # Отмечаем заранее: письмо не должно уйти дважды, даже если webhook придёт повторно
    if not Order.objects.filter(pk=order.pk, receipt_sent_at__isnull=True).update(receipt_sent_at=timezone.now()):
        return False
    user = order.user
    licenses = list(License.objects.filter(order=order).select_related("product", "edition"))
    with translation.override(email_language(order.language)):
        set_password_url = ""
        if not user.has_usable_password():
            uid = urlsafe_base64_encode(force_bytes(user.pk))
            set_password_url = _absolute(reverse("accounts:password_reset_confirm",
                                                 args=[uid, default_token_generator.make_token(user)]))
        context = {
            "order": order,
            "user": user,
            "items": [{"license": lic, "links": download_links(lic), "term": _term_name(lic, order),
                       "diskforge": bool(lic.edition_id and lic.edition and lic.edition.diskforge_edition),
                       "corporate": bool(lic.edition_id and lic.edition and lic.edition.diskforge_edition == "corporate"),
                       "needs_code": bool(lic.edition_id and lic.edition and lic.edition.diskforge_edition == "personal"
                                          and not order.hardware_code)}
                      for lic in licenses],
            "days": SIGNED_DOWNLOAD_DAYS,
            "cabinet_url": _absolute(reverse("accounts:cabinet")),
            "set_password_url": set_password_url,
            "support_email": settings.CONTACT_EMAIL,
        }
        subject = translation.gettext("Ваша покупка: %(item)s — TechVault") % {"item": order.item_title}
        body = render_to_string("payments/email/purchase.txt", context)
    try:
        EmailMessage(subject=subject, body=body, from_email=settings.DEFAULT_FROM_EMAIL, to=[user.email]).send()
        return True
    except Exception:
        log.exception("Не удалось отправить письмо о покупке по заказу %s", order.pk)
        Order.objects.filter(pk=order.pk).update(receipt_sent_at=None)
        return False


def license_download(request, token):
    """Скачивание по ссылке из письма о покупке — без входа на сайт, пока лицензия действует."""
    from catalog.views import _serve_file

    from .models import License

    try:
        data = signing.loads(token, salt=_SALT, max_age=SIGNED_DOWNLOAD_DAYS * 24 * 3600)
    except signing.BadSignature:
        raise Http404
    lic = get_object_or_404(License.objects.select_related("product"), pk=data.get("l"), user_id=data.get("u"))
    product = lic.product
    if not lic.is_active:
        return redirect(product)
    os_name = request.GET.get("os")
    if os_name:
        build = product.build_for(os_name)
        if build is None:
            raise Http404
        return _serve_file(request, product, build.file)
    if product.file:
        return _serve_file(request, product, product.file)
    if len(product.os_builds) == 1:
        return _serve_file(request, product, product.os_builds[0].file)
    return redirect(product.get_absolute_url() + "#downloads")
