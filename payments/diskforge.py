"""Связь заказов сайта с подписанными лицензиями DiskForge (приложение diskforge_licensing).

1. Оплаченный заказ издания с «лицензией DiskForge» создаёт заказ DiskForge (LicenseOrder) со статусом
   «ожидает проверки» — по одному на лицензию сайта (номер tv-license-<id>).
2. Администратор в Django admin → «Заказы DiskForge» сверяет оплату и выполняет «Подтвердить проверенную
   оплату и выдать лицензию». Сайт сам лицензию не выдаёт.
3. После выдачи покупателю уходит письмо с файлом .license и кодом активации DF2-…; в кабинете они же.

Код оборудования Personal покупатель указывает при покупке, в кабинете или присылает по e-mail —
тогда его вписывает администратор в заказе DiskForge.
"""
import logging
import re

from django.conf import settings
from django.core.mail import EmailMessage
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.template.loader import render_to_string
from django.utils import translation

log = logging.getLogger(__name__)

HW_RE = re.compile(r"[0-9a-f]{64}")
_SESSION_KEY = "df_hardware_code"


def clean_hardware_code(value):
    code = "".join((value or "").split()).lower()
    return code if HW_RE.fullmatch(code) else ""


def external_id(license_, seat=1):
    """Номер заказа DiskForge: tv-license-<id>, у нескольких мест — tv-license-<id>-2, -3…"""
    return f"tv-license-{license_.pk}" if seat == 1 else f"tv-license-{license_.pk}-{seat}"


def license_orders_for(license_):
    from django.db.models import Q

    from diskforge_licensing.models import LicenseOrder

    base = external_id(license_)
    return list(LicenseOrder.objects.filter(Q(external_order_id=base) | Q(external_order_id__startswith=base + "-"))
                .select_related("issued_license").order_by("pk"))


def license_order_for(license_):
    found = license_orders_for(license_)
    return found[0] if found else None


def product_wants_code(product):
    return any(e.diskforge_edition == "personal" for e in product.active_editions)


def remember_hardware_code(request, product):
    """Код оборудования из формы покупки — в сессию до создания заказа (оплата по счёту идёт через
    отдельную страницу). Неверный код не мешает покупке: его можно указать позже в кабинете."""
    raw = request.POST.get("hardware_code", "")
    if not raw.strip():
        return
    code = clean_hardware_code(raw)
    if code:
        request.session[_SESSION_KEY] = {"product": product.pk, "code": code}
    else:
        from django.contrib import messages
        from django.utils.translation import gettext as _

        messages.warning(request, _("Код оборудования должен состоять из 64 символов 0–9 и a–f. Его можно "
                                    "указать позже в личном кабинете."))


def hardware_code_for_order(request, product):
    data = request.session.get(_SESSION_KEY) or {}
    if product is not None and data.get("product") == product.pk:
        return data.get("code", "")
    return ""


def _customer(order):
    invoice = getattr(order, "invoice", None)
    user = order.user
    company = (invoice.company_name.strip() if invoice is not None else "")
    is_company = bool(invoice is not None and invoice.tax_id.strip() and company)
    name = (user.get_full_name() or "").strip() or company or user.username
    email = (invoice.email if invoice is not None and invoice.email else user.email) or ""
    return {"customer": name[:200], "customer_kind": "company" if is_company else "individual",
            "company": company[:200] if is_company else "", "email": email}


def _payment_reference(order):
    invoice = getattr(order, "invoice", None)
    if invoice is not None:
        return f"invoice {invoice.number}"
    return order.provider_payment_id or f"{order.provider}-{order.pk}"


def on_order_paid(order):
    """Заказ DiskForge для каждой лицензии сайта, у издания которой включена «лицензия DiskForge»."""
    from diskforge_licensing.models import LicenseOrder

    created = 0
    for lic in order.licenses.select_related("edition", "product"):
        edition = lic.edition
        if edition is None or not edition.diskforge_edition:
            continue
        features = [f.strip() for f in edition.diskforge_features.split(",") if f.strip()]
        seats = order.quantity if not order.bundle_id else 1
        fields = {
            **_customer(order),
            "edition": edition.diskforge_edition,
            "machine_id": order.hardware_code if edition.diskforge_edition == "personal" else "",
            "lifetime_upgrades": edition.diskforge_lifetime,
            "features": features,
            "amount": order.unit_amount if not order.bundle_id else None,
            "currency": order.currency,
            "payment_reference": _payment_reference(order),
        }
        if edition.diskforge_lifetime:
            fields["updates_until"] = None
        elif lic.expires_at:
            fields["updates_until"] = lic.expires_at.date()
        # Каждое место — отдельная подписанная лицензия (Company: место техника)
        for seat in range(1, seats + 1):
            _record, was_created = LicenseOrder.objects.get_or_create(external_order_id=external_id(lic, seat),
                                                                      defaults=fields)
            created += was_created
    if created:
        log.info("Заказ сайта %s: создано заказов DiskForge на проверку: %s", order.pk, created)
    return created


def site_license_for(license_order):
    from .models import License

    m = re.fullmatch(r"tv-license-(\d+)(?:-\d+)?", license_order.external_order_id)
    return License.objects.select_related("order", "user").filter(pk=m.group(1)).first() if m else None


def _customer_language(license_order):
    """Язык сайта при покупке. У заказа, созданного вручную (перевыпуск), — из последней покупки на этот e-mail."""
    from django.db.models import Q

    from core.language import email_language

    from .models import Order

    site_license = site_license_for(license_order)
    order = site_license.order if site_license is not None else None
    if order is None:
        order = (Order.objects.filter(Q(user__email__iexact=license_order.email)
                                      | Q(invoice__email__iexact=license_order.email))
                 .exclude(language="").order_by("-created_at").first())
    return email_language(order.language if order else "")


def send_license_email(issued_pk):
    """Письмо покупателю с выданной лицензией: файл .license во вложении и код активации."""
    from diskforge_licensing.models import IssuedLicense
    from diskforge_licensing.signing import activation_code

    issued = IssuedLicense.objects.select_related("order").filter(pk=issued_pk).first()
    if issued is None:
        return False
    order = issued.order
    from django.urls import reverse

    with translation.override(_customer_language(order)):
        context = {
            "order": order, "issued": issued, "code": activation_code(issued.license_text),
            "cabinet_url": settings.SITE_URL + reverse("accounts:cabinet"),
            "support_email": settings.CONTACT_EMAIL,
        }
        subject = translation.gettext("Ваша лицензия DiskForge %(edition)s") % {"edition": order.get_edition_display()}
        body = render_to_string("payments/email/diskforge_license.txt", context)
    message = EmailMessage(subject=subject, body=body, from_email=settings.DEFAULT_FROM_EMAIL, to=[order.email])
    # Файл лицензии — ASCII с переводами строк LF, без преобразования
    message.attach(f"DiskForge-{issued.pk}.license", issued.license_text.encode("ascii"), "application/octet-stream")
    try:
        message.send()
    except Exception:
        log.exception("Не удалось отправить лицензию DiskForge %s", issued.pk)
        return False
    from diskforge_licensing.services import audit

    if issued.created_by is not None:
        audit(order, issued.created_by, "license_emailed", license_id=str(issued.pk), to=order.email)
    return True


@receiver(post_save, sender="diskforge_licensing.IssuedLicense")
def _email_issued_license(sender, instance, created, raw=False, **kwargs):
    if created and not raw:
        from django.db import transaction

        transaction.on_commit(lambda: send_license_email(instance.pk))


def _own_license(request, pk):
    from django.shortcuts import get_object_or_404

    from .models import License

    return get_object_or_404(License, pk=pk, user=request.user)


def hardware_code_view(request, pk):
    """Покупатель указывает код оборудования Personal в кабинете — до выдачи лицензии."""
    from django.contrib import messages
    from django.http import Http404
    from django.shortcuts import redirect
    from django.utils.translation import gettext as _

    if request.method != "POST" or not request.user.is_authenticated:
        raise Http404
    record = license_order_for(_own_license(request, pk))
    if record is None or record.edition != "personal":
        raise Http404
    if hasattr(record, "issued_license"):
        messages.error(request, _("Лицензия уже выдана — для другого компьютера напишите нам, мы оформим перевыпуск."))
        return redirect("accounts:cabinet")
    code = clean_hardware_code(request.POST.get("hardware_code", ""))
    if not code:
        messages.error(request, _("Код оборудования должен состоять из 64 символов 0–9 и a–f."))
        return redirect("accounts:cabinet")
    type(record).objects.filter(pk=record.pk).update(machine_id=code)
    messages.success(request, _("Код оборудования сохранён. Лицензию пришлём на e-mail после проверки оплаты."))
    return redirect("accounts:cabinet")


def license_file_view(request, pk, kind):
    """Скачивание выданной лицензии DiskForge владельцем: файл .license или код активации.
    pk — заказ DiskForge (у покупки нескольких мест их несколько)."""
    from django.contrib.auth.views import redirect_to_login
    from django.http import Http404, HttpResponse

    from diskforge_licensing.models import LicenseOrder
    from diskforge_licensing.signing import activation_code

    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    if kind not in ("license", "activation"):
        raise Http404
    from django.shortcuts import get_object_or_404

    record = get_object_or_404(LicenseOrder.objects.select_related("issued_license"), pk=pk)
    owner = site_license_for(record)
    if owner is None or owner.user_id != request.user.pk:
        raise Http404
    issued = getattr(record, "issued_license", None)
    if issued is None or record.payment_status != LicenseOrder.PaymentStatus.PAID:
        raise Http404
    body = issued.license_text if kind == "license" else activation_code(issued.license_text) + "\n"
    extension = "license" if kind == "license" else "activation.txt"
    response = HttpResponse(body.encode("ascii"), content_type="application/octet-stream")
    response["Content-Disposition"] = f'attachment; filename="DiskForge-{issued.pk}.{extension}"'
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response
