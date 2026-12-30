"""Связь заказов сайта с подписанными лицензиями DiskForge (приложение diskforge_licensing).

1. Оплаченный заказ издания с «лицензией DiskForge» создаёт заказ DiskForge (LicenseOrder) со статусом
   «ожидает проверки» — по одному на лицензию сайта (номер tv-license-<id>).
2. Администратор в Django admin → «Заказы DiskForge» сверяет оплату и выполняет «Подтвердить проверенную
   оплату и выдать лицензию». Сайт сам лицензию не выдаёт.
3. После выдачи покупателю уходит письмо с файлом .license и кодом активации DF2-…; в кабинете они же.

Срок лицензии сайта (издание «на 1 год», подписка) подписывается в ключе как expires_on; бессрочная — без срока.
Corporate — один ключ на список компьютеров (1–64). Продление подписки создаёт заказ на новый ключ: офлайн-ключ
сам не продлевается.

Код оборудования Personal покупатель указывает при покупке, в кабинете или присылает по e-mail —
тогда его вписывает администратор в заказе DiskForge.
"""
import datetime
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
MAX_COMPUTERS = 64  # предел формата Corporate
# tv-license-<лицензия сайта>[-<место>][-r<заказ-продление> | -m<номер перевыпуска>]
_ID_RE = re.compile(r"tv-license-(?P<license>\d+)(?:-(?P<seat>\d+))?(?:-(?P<kind>[rm])(?P<number>\d+))?")


def clean_hardware_code(value):
    code = "".join((value or "").split()).lower()
    return code if HW_RE.fullmatch(code) else ""


def clean_hardware_codes(value):
    """Список кодов Corporate → (коды без повторов, непонятные строки)."""
    codes, wrong = [], []
    for part in re.split(r"[,;\s]+", (value or "").strip()):
        code = clean_hardware_code(part)
        if code and code not in codes:
            codes.append(code)
        elif part and not code:
            wrong.append(part)
    return codes, wrong


def external_id(license_, seat=1):
    """Номер заказа DiskForge: tv-license-<id>, у нескольких мест — tv-license-<id>-2, -3…"""
    return f"tv-license-{license_.pk}" if seat == 1 else f"tv-license-{license_.pk}-{seat}"


def license_orders_for(license_):
    from django.db.models import Q

    from diskforge_licensing.models import LicenseOrder

    base = external_id(license_)
    return list(LicenseOrder.objects.filter(Q(external_order_id=base) | Q(external_order_id__startswith=base + "-"))
                .select_related("issued_license").order_by("pk"))


def cabinet_orders(license_):
    """Заказы DiskForge для кабинета: по каждому месту — последняя выданная лицензия и та, что готовится ей на смену."""
    seats = {}
    for record in license_orders_for(license_):
        match = _ID_RE.fullmatch(record.external_order_id)
        if match is None:
            continue
        record.seat, record.is_renewal = int(match["seat"] or 1), bool(match["kind"])
        record.computers = record.corporate_machines.split()
        record.computers_limit = computers_limit(record)
        seats.setdefault(record.seat, []).append(record)
    result = []
    for _seat, records in sorted(seats.items()):
        issued = [r for r in records if hasattr(r, "issued_license")]
        result += issued[-1:]
        if records[-1] not in issued:
            result.append(records[-1])
    return result


def computers_limit(license_order):
    """Сколько компьютеров оплачено в Corporate; у цены за издание целиком — предел формата."""
    site_license = site_license_for(license_order)
    if site_license is None:
        return MAX_COMPUTERS
    order, edition = site_license.order, site_license.edition
    if order is not None and not order.bundle_id and edition is not None and edition.per_unit:
        return min(order.quantity, MAX_COMPUTERS)
    return min(site_license.max_devices or MAX_COMPUTERS, MAX_COMPUTERS)


def reissue_id(license_order):
    """Номер заказа на перевыпуск: лицензия остаётся у того же покупателя и видна в его кабинете."""
    from diskforge_licensing.models import LicenseOrder

    root = re.sub(r"-[rm]\d+$", "", license_order.external_order_id)[:110]
    taken = set(LicenseOrder.objects.filter(external_order_id__startswith=f"{root}-m")
                .values_list("external_order_id", flat=True))
    return next(name for n in range(1, len(taken) + 2) if (name := f"{root}-m{n}") not in taken)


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


def _customer(order, corporate=False):
    invoice = getattr(order, "invoice", None)
    user = order.user
    company = (invoice.company_name.strip() if invoice is not None else "")
    is_company = corporate or bool(invoice is not None and invoice.tax_id.strip() and company)
    name = (user.get_full_name() or "").strip() or company or user.username
    email = (invoice.email if invoice is not None and invoice.email else user.email) or ""
    return {"customer": name[:200], "customer_kind": "company" if is_company else "individual",
            "company": company[:200] if is_company else "", "email": email}


def _payment_reference(order):
    invoice = getattr(order, "invoice", None)
    if invoice is not None:
        return f"invoice {invoice.number}"
    return order.provider_payment_id or f"{order.provider}-{order.pk}"


def _terms(license_, lifetime_upgrades):
    """Сроки подписанной лицензии: использование (expires_on, дата UTC включительно) и обновления."""
    end = license_.expires_at.astimezone(datetime.timezone.utc).date() if license_.expires_at else None
    terms = {"expires_on": end}
    if lifetime_upgrades:
        terms["updates_until"] = None
    elif end:
        terms["updates_until"] = end  # пока лицензия действует, доступны и обновления 2.x
    return terms


def on_order_paid(order):
    """Заказ DiskForge для каждой лицензии сайта, у издания которой включена «лицензия DiskForge»."""
    from diskforge_licensing.models import LicenseOrder

    created = 0
    for lic in order.licenses.select_related("edition", "product"):
        edition = lic.edition
        if edition is None or not edition.diskforge_edition:
            continue
        features = [f.strip() for f in edition.diskforge_features.split(",") if f.strip()]
        corporate = edition.diskforge_edition == "corporate"
        seats = order.quantity if not order.bundle_id and not corporate else 1  # Corporate — один ключ на всех
        fields = {
            **_customer(order, corporate),
            **_terms(lic, edition.diskforge_lifetime),
            "edition": edition.diskforge_edition,
            "machine_id": order.hardware_code if edition.diskforge_edition == "personal" else "",
            "lifetime_upgrades": edition.diskforge_lifetime,
            "features": features,
            "amount": None if order.bundle_id else order.amount if corporate else order.unit_amount,
            "currency": order.currency,
            "payment_reference": _payment_reference(order),
        }
        # Каждое место — отдельная подписанная лицензия (Company: место техника)
        for seat in range(1, seats + 1):
            _record, was_created = LicenseOrder.objects.get_or_create(external_order_id=external_id(lic, seat),
                                                                      defaults=fields)
            created += was_created
    if created:
        log.info("Заказ сайта %s: создано заказов DiskForge на проверку: %s", order.pk, created)
    return created


def on_license_extended(license_, order):
    """Подписка продлена (order — заказ-продление): прежний ключ закончится в свой срок, нужен новый.
    Покупатель и компьютеры — из прежнего; выдаёт, как всегда, администратор."""
    from diskforge_licensing.models import LicenseOrder

    if not license_.expires_at:
        return
    latest = {}
    for record in license_orders_for(license_):
        if match := _ID_RE.fullmatch(record.external_order_id):
            latest[int(match["seat"] or 1)] = record
    for seat, record in latest.items():
        terms = _terms(license_, record.lifetime_upgrades)
        if record.payment_status == LicenseOrder.PaymentStatus.REFUNDED:
            continue
        if not hasattr(record, "issued_license"):
            LicenseOrder.objects.filter(pk=record.pk, issued_license__isnull=True).update(**terms)
            continue
        copied = ("customer", "email", "customer_kind", "company", "edition", "machine_id", "corporate_machines",
                  "lifetime_upgrades", "features")
        LicenseOrder.objects.get_or_create(external_order_id=f"{external_id(license_, seat)}-r{order.pk}", defaults={
            **{name: getattr(record, name) for name in copied}, **terms,
            "amount": order.amount if len(latest) == 1 and not order.bundle_id else None,
            "currency": order.currency, "payment_reference": _payment_reference(order)})


def site_license_for(license_order):
    from .models import License

    m = _ID_RE.fullmatch(license_order.external_order_id)
    return License.objects.select_related("order", "user", "edition").filter(pk=m["license"]).first() if m else None


def site_order_for(license_order):
    """Заказ сайта, которым оплачена лицензия: у продления подписки — заказ-продление."""
    from .models import Order

    m = _ID_RE.fullmatch(license_order.external_order_id)
    if m and m["kind"] == "r":
        return Order.objects.filter(pk=m["number"], renews__isnull=False).first()
    site_license = site_license_for(license_order)
    return site_license.order if site_license is not None else None


def _customer_language(license_order):
    """Язык сайта при покупке. У заказа, созданного вручную (перевыпуск), — из последней покупки на этот e-mail."""
    from django.db.models import Q

    from core.language import email_language

    from .models import Order

    order = site_order_for(license_order)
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
            "support_email": settings.CONTACT_EMAIL, "computers": order.corporate_machines.split(),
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
    """Покупатель указывает в кабинете код оборудования Personal или список компьютеров Corporate — до выдачи."""
    from django.contrib import messages
    from django.http import Http404
    from django.shortcuts import redirect
    from django.utils.translation import gettext as _

    if request.method != "POST" or not request.user.is_authenticated:
        raise Http404
    records = [r for r in cabinet_orders(_own_license(request, pk)) if r.edition in ("personal", "corporate")]
    if wanted := request.POST.get("record"):
        records = [r for r in records if str(r.pk) == wanted]
    if not records:
        raise Http404
    record = records[-1]  # если готовится замена выданной лицензии — она
    if hasattr(record, "issued_license"):
        messages.error(request, _("Лицензия уже выдана — для другого компьютера напишите нам, мы оформим перевыпуск."))
        return redirect("accounts:cabinet")
    if record.edition == "corporate":
        codes, wrong = clean_hardware_codes(request.POST.get("hardware_code", "")[:20000])
        company = " ".join(request.POST.get("company", "").split())[:200] or record.company
        if wrong or not codes or not company.isprintable():
            messages.error(request, _("Каждый код оборудования должен состоять из 64 символов 0–9 и a–f."))
        elif len(codes) > record.computers_limit:
            messages.error(request, _("В лицензию входит компьютеров: %(limit)s, а в списке — %(count)s.") % {
                "limit": record.computers_limit, "count": len(codes)})
        elif not company:
            messages.error(request, _("Укажите название компании."))
        elif type(record).objects.filter(pk=record.pk, issued_license__isnull=True).update(
                corporate_machines="\n".join(sorted(codes)), company=company, customer_kind="company"):
            messages.success(request, _("Список компьютеров сохранён. Лицензию пришлём на e-mail после проверки оплаты."))
        return redirect("accounts:cabinet")
    code = clean_hardware_code(request.POST.get("hardware_code", ""))
    if not code:
        messages.error(request, _("Код оборудования должен состоять из 64 символов 0–9 и a–f."))
        return redirect("accounts:cabinet")
    type(record).objects.filter(pk=record.pk, issued_license__isnull=True).update(machine_id=code)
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
