"""Настройки Paddle: ключи из Панели (в базе, зашифрованы) или из файла на сервере (PADDLE_*).

В Панели хранятся два набора ключей — песочница и боевой, и переключатель, какой из них работает.
Пока в Панели ничего не включено, действуют переменные окружения.
Шифрование — Fernet с ключом, полученным из DJANGO_SECRET_KEY: копия одной только базы ключей не выдаёт.
"""
import base64
import hashlib
from dataclasses import dataclass, field

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.urls import reverse
from django.utils.translation import gettext as _

SANDBOX, LIVE = "sandbox", "live"
MODES = (SANDBOX, LIVE)


def _cipher():
    secrets = [settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS]
    return MultiFernet([
        Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"techvault.paddle.v1:" + s.encode()).digest()))
        for s in secrets])


def encrypt(value):
    return _cipher().encrypt(value.encode()).decode() if value else ""


def decrypt(value):
    """Пустая строка, если значения нет или DJANGO_SECRET_KEY сменился (ключи нужно ввести заново)."""
    if not value:
        return ""
    try:
        return _cipher().decrypt(value.encode()).decode()
    except InvalidToken:
        return ""


@dataclass(frozen=True)
class PaddleConfig:
    api_key: str = field(default="", repr=False)
    client_token: str = field(default="", repr=False)
    webhook_secret: str = field(default="", repr=False)
    sandbox: bool = True
    from_panel: bool = False


def file_config():
    return PaddleConfig(settings.PADDLE_API_KEY, settings.PADDLE_CLIENT_TOKEN, settings.PADDLE_WEBHOOK_SECRET,
                        settings.PADDLE_SANDBOX)


def panel_config(mode):
    from .models import PaddleKeys

    keys = PaddleKeys.objects.filter(mode=mode).first() or PaddleKeys(mode=mode)
    return PaddleConfig(keys.api_key, keys.client_token, keys.webhook_secret, mode == SANDBOX, from_panel=True)


def active_config():
    """Настройки, с которыми сайт работает сейчас."""
    from .models import PaymentSettings

    mode = PaymentSettings.load().paddle_mode
    return panel_config(mode) if mode else file_config()


def webhook_url():
    return settings.SITE_URL + reverse("paddle_webhook")


def payment_link_url():
    return settings.SITE_URL + reverse("paddle_payment_link")


def _explain(exc):
    from .providers import PaddleError

    if isinstance(exc, PaddleError):
        if exc.status == 401 or exc.code in {"authentication_malformed", "invalid_token"}:
            return _("Paddle не принял API-ключ. Проверьте, что он скопирован целиком и относится к этому режиму.")
        if exc.status == 403:
            return _("Paddle отклонил запрос (%(detail)s). Проверьте, что ключ от этого режима и у него есть "
                     "право записи на notification settings.") % {"detail": exc.detail}
        return _("Ответ Paddle: %(detail)s") % {"detail": exc.detail}
    return _("Нет связи с Paddle. Попробуйте позже.")


class PaddleSetupError(Exception):
    """Понятное администратору объяснение, почему Paddle не подключился. rejected — ключ точно не подходит."""

    def __init__(self, message, rejected=False):
        self.rejected = rejected
        super().__init__(message)


def _call(config, *args):
    from .providers import PaddleError, PaddleProvider

    try:
        return PaddleProvider(config)._api(*args)
    except (PaddleError, OSError, ValueError, KeyError) as exc:
        raise PaddleSetupError(_explain(exc), rejected=getattr(exc, "status", 0) in (401, 403)) from exc


def verify_key(config):
    """Список адресов уведомлений в Paddle; заодно проверка, что ключ действует."""
    return _call(config, "GET", "/notification-settings?per_page=200")


def _ours(destinations):
    return next((d for d in destinations if d.get("destination", "").rstrip("/") == webhook_url().rstrip("/")), None)


def check(config):
    """Проверяет ключ и уведомления. Возвращает список замечаний (пустой — всё в порядке)."""
    from .providers import PaddleProvider

    dest = _ours(verify_key(config))
    if dest is None:
        return [_("В Paddle нет адреса уведомлений этого сайта — нажмите «Подключить уведомления».")]
    notes = []
    if not dest.get("active", True):
        notes.append(_("Адрес уведомлений в Paddle отключён."))
    names = {e.get("name") for e in dest.get("subscribed_events", [])}
    missing = [e for e in PaddleProvider.WEBHOOK_EVENTS if e not in names]
    if missing:
        notes.append(_("Не включены события: %(events)s.") % {"events": ", ".join(missing)})
    remote = dest.get("endpoint_secret_key")
    if remote and remote != config.webhook_secret:
        notes.append(_("Секрет уведомлений на сайте не совпадает с Paddle — нажмите «Подключить уведомления»."))
    return notes


def connect_webhook(config):
    """Создаёт в Paddle адрес уведомлений сайта (или находит и исправляет готовый) и возвращает его секрет."""
    from .providers import PaddleProvider

    if not webhook_url().startswith("https://"):
        raise PaddleSetupError(_("Адрес сайта должен начинаться с https:// — по http Paddle уведомления не шлёт."))
    body = {"description": "TechVault", "destination": webhook_url(),
            "subscribed_events": PaddleProvider.WEBHOOK_EVENTS, "api_version": 1}
    dest = _ours(verify_key(config))
    if dest is None:
        dest = _call(config, "POST", "/notification-settings", {**body, "type": "url"})
    else:
        dest = _call(config, "PATCH", f"/notification-settings/{dest['id']}", {**body, "active": True})
    secret = dest.get("endpoint_secret_key", "")
    if not secret:
        raise PaddleSetupError(_("Paddle не прислал секрет. Скопируйте его в кабинете Paddle (Developer tools → "
                                 "Notifications) и вставьте в поле «Секрет уведомлений»."))
    return secret
