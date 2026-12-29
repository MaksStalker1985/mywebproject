"""Вход программы, проверка токена и обёртка для всех адресов API."""
import functools
import json
import logging
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import authenticate
from django.core.exceptions import PermissionDenied, SuspiciousOperation
from django.http import Http404, JsonResponse
from django.http.multipartparser import MultiPartParserError
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.translation import gettext as _
from django.views.decorators.csrf import csrf_exempt

from accounts import roles
from core.utils import client_ip

from .models import AdminDevice, AdminLog

log = logging.getLogger(__name__)

# Неудачные входы считаются по журналу в базе: кеш без Redis у каждого процесса gunicorn свой
LOGIN_WINDOW = timedelta(minutes=15)
LOGIN_LIMIT_IP = 10
LOGIN_LIMIT_USER = 30
MAX_BODY = 64 * 1024


class ApiError(Exception):
    def __init__(self, code, message, status=400, **extra):
        super().__init__(message)
        self.code, self.message, self.status, self.extra = code, message, status, extra


def error(code, message, status=400, **extra):
    return JsonResponse({"error": code, "message": str(message), **extra}, status=status)


def write_log(request, action, target="", ok=True, details="", **extra):
    device = getattr(request, "admin_device", None)
    user = extra.pop("user", None) or (device.user if device else None)
    return AdminLog.objects.create(
        action=action, target=str(target)[:100], ok=ok, details=str(details)[:500], ip=client_ip(request)[:45],
        user=user, username=user.get_username()[:150] if user else "",
        device=device, device_name=device.name if device else extra.pop("device_name", ""), **extra)


def _json_body(request, limit):
    if request.method != "POST":
        return {}
    if request.content_type != "application/json":
        raise ApiError("invalid_request", _("Ожидается запрос в формате JSON."), 415)
    try:
        if int(request.META.get("CONTENT_LENGTH") or 0) > limit:
            raise ApiError("invalid_request", _("Слишком большой запрос."), 413)
        data = json.loads(request.body or b"{}")
    except (ValueError, UnicodeDecodeError):
        data = None
    if not isinstance(data, dict):
        raise ApiError("invalid_request", _("Не удалось разобрать запрос."))
    return data


def _authenticate_device(request):
    scheme, _sep, token = request.headers.get("Authorization", "").partition(" ")
    device = AdminDevice.authenticate(token.strip()) if scheme.lower() == "bearer" else None
    if device is None:
        raise ApiError("not_authenticated", _("Нужно войти заново."), 401)
    # Права проверяются при каждом запросе: пользователя могли перевести в другую группу
    if not roles.is_admin(device.user):
        raise ApiError("forbidden", _("У этой учётной записи нет доступа к Панели управления."), 403)
    device.touch(client_ip(request))
    request.admin_device, request.user = device, device.user


def api(*methods, public=False, max_body=MAX_BODY, multipart=False, raw=False):
    """Адрес API: только HTTPS (кроме разработки), вход по токену, ошибки — всегда JSON. Cookie сайта
    не учитываются, поэтому CSRF-токен не нужен. multipart — разрешены картинки, raw — тело читает сам адрес."""
    def decorator(view):
        @csrf_exempt
        @functools.wraps(view)
        def wrapper(request, *args, **kwargs):
            try:
                if not (request.is_secure() or settings.DEBUG):
                    raise ApiError("https_required", _("API работает только по HTTPS."), 403)
                if request.method not in methods:
                    raise ApiError("method_not_allowed", _("Метод не поддерживается."), 405)
                if not public:
                    _authenticate_device(request)
                form = multipart and request.content_type == "multipart/form-data"
                request.data = {} if raw or form else _json_body(request, max_body)
                response = JsonResponse(view(request, *args, **kwargs))
            except ApiError as exc:
                response = error(exc.code, exc.message, exc.status, **exc.extra)
            except PermissionDenied as exc:
                response = error("forbidden", str(exc) or _("Недостаточно прав."), 403)
            except Http404:
                response = error("not_found", _("Не найдено."), 404)
            except (MultiPartParserError, SuspiciousOperation):
                response = error("invalid_request", _("Не удалось разобрать запрос."), 400)
            except Exception:
                log.exception("Ошибка API администратора: %s %s", request.method, request.path)
                response = error("server_error", _("Ошибка на сервере. Подробности — в журнале сайта."), 500)
            response["Cache-Control"] = "no-store"
            return response
        return wrapper
    return decorator


def login_device(request):
    """Проверяет логин и пароль и создаёт устройство. Возвращает (device, token)."""
    data = request.data
    username, password = data.get("username"), data.get("password")
    name = " ".join(str(data.get("device_name") or "").split())[:100] or _("Без названия")
    if not isinstance(username, str) or not isinstance(password, str) or not username.strip() or not password:
        raise ApiError("invalid_request", _("Введите логин и пароль."))
    username = username.strip()
    login_key = salted_hmac("adminapi.login", username.lower()).hexdigest()
    # Попытка записывается до проверки пароля — параллельные запросы лимит не обойдут
    attempt = write_log(request, AdminLog.Action.LOGIN_FAILED, ok=False, login_key=login_key, device_name=name)
    failed = AdminLog.objects.filter(action=AdminLog.Action.LOGIN_FAILED,
                                     created_at__gt=timezone.now() - LOGIN_WINDOW)
    if (failed.filter(ip=attempt.ip).count() > LOGIN_LIMIT_IP
            or failed.filter(login_key=login_key).count() > LOGIN_LIMIT_USER):
        attempt.delete()
        raise ApiError("too_many_attempts", _("Слишком много попыток входа. Попробуйте через 15 минут."), 429)
    user = authenticate(request, username=username, password=password)
    if user is None:
        raise ApiError("invalid_credentials", _("Неверный логин или пароль."), 401)
    if not roles.is_admin(user):
        AdminLog.objects.filter(pk=attempt.pk).update(user=user, username=user.get_username()[:150],
                                                      details=_("Нет доступа к Панели управления"))
        raise ApiError("forbidden", _("У этой учётной записи нет доступа к Панели управления."), 403)
    device, token = AdminDevice.issue(user, name, attempt.ip)
    AdminLog.objects.filter(pk=attempt.pk).update(action=AdminLog.Action.LOGIN, ok=True, user=user, device=device,
                                                  username=user.get_username()[:150])
    return device, token
