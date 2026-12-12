"""Trusted server-side entry points; no anonymous HTTP issuance endpoint."""
import uuid

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from .models import AuditEvent, IssuedLicense, LicenseOrder
from .signing import sign_order


def require_operator(actor):
    permissions = ("diskforge_licensing.change_licenseorder", "diskforge_licensing.verify_payment", "diskforge_licensing.issue_license")
    if not actor or not actor.is_authenticated or not actor.is_active or not actor.is_staff or not actor.has_perms(permissions):
        raise PermissionDenied("Требуются права сотрудника на изменение заказа, проверку оплаты и выдачу лицензии.")


def audit(order, actor, event, **details):
    return AuditEvent.objects.create(order=order, actor=actor, actor_name=actor.get_username()[:254], event=event, details=details)


@transaction.atomic
def confirm_payment_and_issue(order_id, *, actor):
    """Call only AFTER the operator independently verifies the actual payment."""
    require_operator(actor)
    order = LicenseOrder.objects.select_for_update().get(pk=order_id)
    if order.payment_status == LicenseOrder.PaymentStatus.REFUNDED:
        raise ValidationError("После возврата средств выдача лицензии запрещена.")
    existing = IssuedLicense.objects.filter(order=order).first()
    if existing:
        if order.payment_status != LicenseOrder.PaymentStatus.PAID:
            raise ValidationError("Состояние заказа и лицензии не согласовано.")
        return existing, False
    order.full_clean()
    if not order.payment_reference.strip():
        raise ValidationError("Укажите проверенный номер платежа / транзакции в заказе.")
    identifier = uuid.uuid4()
    # Signing errors roll back both payment verification and database writes.
    text, checksum, snapshot = sign_order(order, identifier)
    order.payment_status = LicenseOrder.PaymentStatus.PAID
    order.verified_by = actor
    order.verified_at = timezone.now()
    order.save()
    issued = IssuedLicense.objects.create(id=identifier, order=order, license_text=text, license_sha256=checksum, snapshot=snapshot, created_by=actor)
    audit(order, actor, "payment_verified", payment_reference=order.payment_reference)
    audit(order, actor, "license_issued", license_id=str(identifier), sha256=checksum, lifetime_upgrades=order.lifetime_upgrades)
    return issued, True


@transaction.atomic
def mark_payment_refunded(order_id, *, actor, reason):
    require_operator(actor)
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 1000:
        raise ValidationError("Укажите причину возврата, до 1000 символов.")
    order = LicenseOrder.objects.select_for_update().get(pk=order_id)
    if order.payment_status == LicenseOrder.PaymentStatus.REFUNDED:
        return
    order.payment_status = LicenseOrder.PaymentStatus.REFUNDED
    order.save(update_fields=("payment_status", "updated_at"))
    audit(order, actor, "payment_refunded", reason=reason)
    # Existing offline license files cannot be remotely revoked by this database update.
