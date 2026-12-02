"""Письма по счетам. Клиенту — на языке, на котором он запросил счёт; администратору — на языке сайта по умолчанию."""
import logging

from django.conf import settings
from django.core.mail import EmailMessage
from django.template.loader import render_to_string
from django.utils import translation

from .models import InvoiceSettings

log = logging.getLogger(__name__)


def _absolute(request, invoice, lang):
    with translation.override(lang):
        return request.build_absolute_uri(invoice.get_absolute_url())


def _send(subject, template, context, to, lang, reply_to=None):
    try:
        with translation.override(lang):
            body = render_to_string(template, context)
        EmailMessage(subject=subject, body=body, from_email=settings.DEFAULT_FROM_EMAIL,
                     to=to, reply_to=reply_to).send()
        return True
    except Exception:
        log.exception("Не удалось отправить письмо %s на %s", template, to)
        return False


def _context(request, invoice):
    return {
        "invoice": invoice,
        "order": invoice.order,
        "seller": InvoiceSettings.load(),
        "url": _absolute(request, invoice, invoice.language),
    }


def notify_created(request, invoice):
    """Клиенту — счёт и как оплатить; администратору — что пришёл запрос."""
    ctx = _context(request, invoice)
    seller = ctx["seller"]
    with translation.override(invoice.language):
        subject = translation.gettext("Счёт %(number)s — TechVault") % {"number": invoice.number}
    _send(subject, "payments/email/invoice_created.txt", ctx, [invoice.email], invoice.language,
          reply_to=[seller.seller_email])

    admin_lang = settings.LANGUAGE_CODE
    ctx_admin = dict(ctx, url=_absolute(request, invoice, admin_lang))
    with translation.override(admin_lang):
        subject = translation.gettext("Запрошен счёт %(number)s: %(product)s, %(company)s") % {
            "number": invoice.number, "product": invoice.order.product.title, "company": invoice.company_name}
    _send(subject, "payments/email/invoice_admin.txt", ctx_admin, [settings.CONTACT_EMAIL], admin_lang,
          reply_to=[invoice.email])


def notify_payment_link(request, invoice):
    ctx = _context(request, invoice)
    with translation.override(invoice.language):
        subject = translation.gettext("Ссылка на оплату счёта %(number)s") % {"number": invoice.number}
    return _send(subject, "payments/email/invoice_link.txt", ctx, [invoice.email], invoice.language,
                 reply_to=[ctx["seller"].seller_email])


def notify_paid(request, invoice):
    ctx = _context(request, invoice)
    with translation.override(invoice.language):
        ctx["download_url"] = request.build_absolute_uri(invoice.order.product.get_absolute_url())
        subject = translation.gettext("Оплата по счёту %(number)s получена") % {"number": invoice.number}
    return _send(subject, "payments/email/invoice_paid.txt", ctx, [invoice.email], invoice.language,
                 reply_to=[ctx["seller"].seller_email])
