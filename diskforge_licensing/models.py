import re
import uuid
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

FEATURES = ("backup", "restore", "copy", "export", "flash")


def default_features():
    return list(FEATURES)


def default_updates_until():
    return timezone.localdate() + timedelta(days=365)


class LicenseOrder(models.Model):
    class PaymentStatus(models.TextChoices):
        PENDING = "pending", "Ожидает проверки"
        PAID = "paid", "Оплата подтверждена"
        REFUNDED = "refunded", "Возврат"

    external_order_id = models.CharField("Номер заказа сайта", max_length=128, unique=True)
    customer = models.CharField("Имя клиента", max_length=512)
    email = models.EmailField("E-mail", max_length=254)
    customer_kind = models.CharField("Тип клиента", max_length=16, choices=[("individual", "Частное лицо"), ("company", "Компания")], default="individual")
    company = models.CharField("Компания", max_length=512, blank=True)
    edition = models.CharField("Редакция", max_length=16, choices=[("personal", "Personal"), ("technician", "Technician"), ("corporate", "Corporate")])
    corporate_machines = models.TextField("Разрешённые компьютеры Corporate", blank=True, help_text="От 1 до 64 уникальных кодов оборудования, по одному на строку. Изменение списка требует перевыпуска лицензии.")
    machine_id = models.CharField("Код оборудования Personal", max_length=64, blank=True, help_text="64 шестнадцатеричных символа из окна лицензирования клиента; для Technician оставьте пустым.")
    lifetime_upgrades = models.BooleanField("Lifetime Upgrades — пожизненные обновления", default=False)
    expires_on = models.DateField("Срок действия лицензии до (UTC, включительно)", null=True, blank=True, help_text="Пусто: бессрочное использование. Временные лицензии требуют DiskForge 2.2.8 или новее. Это отдельное условие от срока обновлений.")
    updates_until = models.DateField("Обычные обновления до", default=default_updates_until, null=True, blank=True, help_text="При Lifetime Upgrades дата не используется. Обычная лицензия распространяется на версии 2.x.")
    features = models.JSONField("Разрешённые функции", default=default_features)
    amount = models.DecimalField("Сумма заказа", max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal("0.01"))])
    currency = models.CharField("Валюта", max_length=3, default="USD", choices=[("USD", "USD"), ("EUR", "EUR"), ("UAH", "UAH")])
    payment_reference = models.CharField("Номер платежа / транзакции", max_length=256, blank=True, help_text="Обязателен перед подтверждением оплаты. Сверьте платёж в вашей платёжной системе.")
    payment_status = models.CharField("Оплата", max_length=16, choices=PaymentStatus, default=PaymentStatus.PENDING, editable=False)
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="diskforge_verified_orders", editable=False)
    verified_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        verbose_name = "заказ DiskForge"
        verbose_name_plural = "Заказы DiskForge"
        permissions = [("verify_payment", "Can verify DiskForge payments"), ("issue_license", "Can issue DiskForge licenses")]

    def __str__(self):
        return f"{self.external_order_id} — {self.customer}"

    def clean(self):
        super().clean()
        self.customer = self.customer.strip()
        self.company = self.company.strip()
        self.email = self.email.strip()
        self.machine_id = self.machine_id.strip().lower()
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", self.external_order_id):
            raise ValidationError({"external_order_id": "Используйте буквы ASCII, цифры, точку, двоеточие, дефис или подчёркивание."})
        for field in ("customer", "company"):
            value = getattr(self, field)
            if len(value.encode("utf-8")) > 512 or any(ord(char) < 32 or ord(char) == 127 for char in value):
                raise ValidationError({field: "Не более 512 байт UTF-8, без управляющих символов."})
        if not self.customer:
            raise ValidationError({"customer": "Введите имя клиента."})
        if not self.email.isascii():
            raise ValidationError({"email": "Для совместимости с DiskForge используйте ASCII e-mail."})
        if (self.customer_kind == "company") != bool(self.company):
            raise ValidationError({"company": "Укажите компанию только для типа клиента «Компания»."})
        if self.edition == "personal" and not re.fullmatch(r"[0-9a-f]{64}", self.machine_id):
            raise ValidationError({"machine_id": "Для Personal нужен код оборудования из 64 символов."})
        if self.edition == "technician" and self.machine_id:
            raise ValidationError({"machine_id": "Technician не привязывается к коду одного компьютера."})
        if self.edition == "corporate":
            if self.customer_kind != "company" or not self.company:
                raise ValidationError({"company": "Для Corporate требуется компания."})
            members = [x for x in re.split(r"[,\s]+", self.corporate_machines.strip().lower()) if x]
            if not 1 <= len(members) <= 64 or len(set(members)) != len(members) or any(not re.fullmatch(r"[0-9a-f]{64}", x) for x in members):
                raise ValidationError({"corporate_machines": "Укажите от 1 до 64 уникальных кодов оборудования по 64 hex-символа."})
            if self.machine_id:
                raise ValidationError({"machine_id": "Для Corporate используйте отдельное поле списка компьютеров."})
            self.corporate_machines = "\n".join(sorted(members))
        elif self.corporate_machines:
            raise ValidationError({"corporate_machines": "Список компьютеров доступен только для Corporate."})
        if not isinstance(self.features, list) or not self.features or any(not isinstance(f, str) or f not in FEATURES for f in self.features) or len(set(self.features)) != len(self.features):
            raise ValidationError({"features": "Допустим непустой список уникальных функций: backup, restore, copy, export, flash."})
        if self.lifetime_upgrades:
            self.updates_until = None
        elif self.updates_until is None:
            raise ValidationError({"updates_until": "Укажите дату или выберите Lifetime Upgrades."})
        if self.expires_on is not None and self.expires_on < timezone.now().date() and not (self.pk and IssuedLicense.objects.filter(order_id=self.pk).exists()):
            raise ValidationError({"expires_on": "Нельзя выдать уже истёкшую временную лицензию."})
        if self.pk and IssuedLicense.objects.filter(order_id=self.pk).exists():
            old = type(self).objects.get(pk=self.pk)
            protected = ("external_order_id", "customer", "email", "company", "customer_kind", "edition", "machine_id", "corporate_machines", "features", "updates_until", "lifetime_upgrades", "expires_on", "payment_reference", "amount", "currency")
            if any(getattr(old, field) != getattr(self, field) for field in protected):
                raise ValidationError("Данные уже выданной лицензии изменять нельзя. Создайте отдельный заказ на перевыпуск.")


class IssuedLicense(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.OneToOneField(LicenseOrder, on_delete=models.PROTECT, related_name="issued_license")
    license_text = models.TextField(editable=False)
    license_sha256 = models.CharField(max_length=64, editable=False)
    snapshot = models.JSONField(editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        verbose_name = "выданная лицензия"
        verbose_name_plural = "Выданные лицензии"

    def __str__(self):
        return str(self.id)


class AuditEvent(models.Model):
    order = models.ForeignKey(LicenseOrder, on_delete=models.PROTECT, related_name="audit_events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    actor_name = models.CharField(max_length=254)
    event = models.CharField(max_length=40)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        verbose_name = "событие лицензирования"
        verbose_name_plural = "Журнал лицензирования"
