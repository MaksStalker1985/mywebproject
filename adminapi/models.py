"""Устройства программы администратора и журнал их действий."""
import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.utils.translation import gettext_lazy as _

# Устройство, которым не пользовались столько дней, должно войти заново
IDLE_DAYS = 60
TOKEN_PREFIX = "tva_"


def token_digest(token):
    """Токен — 256 случайных бит, поэтому достаточно SHA-256 без соли: перебор невозможен."""
    return hashlib.sha256(token.encode()).hexdigest()


class AdminDevice(models.Model):
    """Вход программы администратора на одном компьютере. Сам токен не хранится — только его хеш."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name=_("пользователь"), on_delete=models.CASCADE,
                             related_name="admin_devices")
    name = models.CharField(_("устройство"), max_length=100)
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    # Меняется вместе с паролем (как у сессий сайта): после смены пароля все устройства входят заново
    auth_hash = models.CharField(max_length=128, editable=False)
    created_at = models.DateTimeField(_("вход выполнен"), auto_now_add=True)
    last_used_at = models.DateTimeField(_("последняя активность"), default=timezone.now)
    last_ip = models.CharField(_("IP-адрес"), max_length=45, blank=True)
    revoked_at = models.DateTimeField(_("отключено"), null=True, blank=True)

    class Meta:
        ordering = ["-last_used_at"]
        verbose_name = _("устройство администратора")
        verbose_name_plural = _("устройства администраторов")

    def __str__(self):
        return self.name

    @classmethod
    def issue(cls, user, name, ip=""):
        """Новое устройство и его токен. Токен показывается один раз — программе при входе."""
        token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        device = cls.objects.create(user=user, name=name, token_hash=token_digest(token),
                                    auth_hash=user.get_session_auth_hash(), last_ip=ip[:45])
        return device, token

    @classmethod
    def authenticate(cls, token):
        """Действующее устройство по токену или None (отключено, давно не использовалось, сменён пароль)."""
        if not token.startswith(TOKEN_PREFIX):
            return None
        device = cls.objects.select_related("user").filter(token_hash=token_digest(token)).first()
        return device if device is not None and device.is_valid else None

    @property
    def is_valid(self):
        return (self.revoked_at is None and self.user.is_active
                and self.last_used_at > timezone.now() - timedelta(days=IDLE_DAYS)
                and constant_time_compare(self.auth_hash, self.user.get_session_auth_hash()))

    def touch(self, ip):
        now = timezone.now()
        if now - self.last_used_at > timedelta(minutes=1) or self.last_ip != ip[:45]:
            self.last_used_at, self.last_ip = now, ip[:45]
            self.save(update_fields=["last_used_at", "last_ip"])

    def revoke(self):
        return bool(type(self).objects.filter(pk=self.pk, revoked_at__isnull=True).update(revoked_at=timezone.now()))


class AdminLog(models.Model):
    """Журнал программы администратора: входы, отказы во входе и все изменения. Записи не редактируются."""

    class Action(models.TextChoices):
        LOGIN = "login", _("Вход")
        LOGIN_FAILED = "login_failed", _("Неудачный вход")
        LOGOUT = "logout", _("Выход")
        DEVICE_REVOKED = "device_revoked", _("Устройство отключено")
        ORDER_STATUS = "order_status", _("Статус заказа")
        ORDER_REFUND = "order_refund", _("Возврат")
        ORDER_INVOICE = "order_invoice", _("Счёт")
        LICENSE = "license", _("Лицензия покупателя")
        DISKFORGE_EDIT = "diskforge_edit", _("Данные заказа DiskForge")
        DISKFORGE_ISSUE = "diskforge_issue", _("Выдача лицензии DiskForge")
        MESSAGE = "message", _("Обращение")
        CONTENT = "content", _("Изменение на сайте")

    user = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name=_("пользователь"), on_delete=models.SET_NULL,
                             null=True, blank=True, related_name="+")
    username = models.CharField(_("пользователь"), max_length=150, blank=True)
    device = models.ForeignKey(AdminDevice, verbose_name=_("устройство"), on_delete=models.SET_NULL,
                               null=True, blank=True, related_name="+")
    device_name = models.CharField(_("устройство"), max_length=100, blank=True)
    action = models.CharField(_("действие"), max_length=20, choices=Action.choices)
    target = models.CharField(_("объект"), max_length=100, blank=True)
    ok = models.BooleanField(_("выполнено"), default=True)
    details = models.CharField(_("подробности"), max_length=500, blank=True)
    ip = models.CharField(_("IP-адрес"), max_length=45, blank=True)
    # Хеш введённого имени — для лимита попыток. Само имя неудачного входа не пишем: туда по ошибке вводят пароль
    login_key = models.CharField(max_length=64, blank=True, editable=False)
    created_at = models.DateTimeField(_("время"), auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = _("запись журнала администратора")
        verbose_name_plural = _("журнал программы администратора")
        indexes = [models.Index(fields=["action", "created_at"], name="adminlog_action_time")]

    def __str__(self):
        return f"{self.get_action_display()} {self.target}".strip()
