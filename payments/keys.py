"""Ключи лицензий: активация в программе и проверка.

Программа отправляет POST (JSON или форма) на /api/licenses/<действие>/:
  activate   — key, product (адрес продукта), device_id, device_name → занимает место устройства
  check      — key, product, device_id → действует ли лицензия на этом устройстве
  deactivate — key, device_id → освобождает место (перенос на другой компьютер)

Ответ — JSON {"valid": true, ...} или {"valid": false, "error": код} со статусом 4xx. Коды ошибок:
invalid_request, not_found, wrong_product, revoked, expired, device_limit, not_activated, too_many_requests.
Описание для разработчика — docs/license-api.md.
"""
import json
import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from core.utils import client_ip

from .models import License, LicenseActivation, normalize_license_key

log = logging.getLogger(__name__)

RATE_LIMIT = 60          # запросов
RATE_WINDOW = 10 * 60    # за 10 минут с одного IP


def _params(request):
    if request.content_type == "application/json":
        try:
            data = json.loads(request.body or b"{}")
        except ValueError:
            return None
        return data if isinstance(data, dict) else None
    return request.POST


def _fail(code, status=400):
    return JsonResponse({"valid": False, "error": code}, status=status)


def _limited(request):
    key = f"licapi:{client_ip(request)}"
    cache.add(key, 0, RATE_WINDOW)
    try:
        return cache.incr(key) > RATE_LIMIT
    except ValueError:
        cache.set(key, 1, RATE_WINDOW)
        return False


def license_info(lic):
    return {
        "valid": True,
        "product": lic.product.slug,
        "edition": lic.edition_name,
        "expires_at": lic.visible_expires_at.isoformat() if lic.visible_expires_at else None,
        "auto_renew": lic.auto_renew,
        "devices": {"used": lic.activations.count(), "max": lic.max_devices},
    }


def _api(action):
    @csrf_exempt
    @require_POST
    def view(request):
        if _limited(request):
            return _fail("too_many_requests", 429)
        data = _params(request)
        if data is None:
            return _fail("invalid_request")
        key = normalize_license_key(str(data.get("key", "")))
        device_id = str(data.get("device_id", "")).strip()[:128]
        if not key or not device_id:
            return _fail("invalid_request")
        lic = License.objects.select_related("product").filter(key=key).first()
        if lic is None:
            return _fail("not_found", 404)
        product = str(data.get("product", "")).strip()
        if action != "deactivate" and product and product != lic.product.slug:
            return _fail("wrong_product", 403)
        return action_view[action](lic, device_id, data)
    return view


def _activate(lic, device_id, data):
    if lic.revoked:
        return _fail("revoked", 403)
    if not lic.is_active:
        return _fail("expired", 403)
    name = str(data.get("device_name", "")).strip()[:100]
    with transaction.atomic():
        # Блокируем лицензию, чтобы два одновременных запроса не превысили лимит
        License.objects.select_for_update().filter(pk=lic.pk).first()
        existing = lic.activations.filter(device_id=device_id).first()
        if existing is None:
            if lic.max_devices and lic.activations.count() >= lic.max_devices:
                return _fail("device_limit", 403)
            try:
                with transaction.atomic():
                    LicenseActivation.objects.create(license=lic, device_id=device_id, device_name=name)
            except IntegrityError:
                pass
        else:
            existing.last_seen_at = timezone.now()
            if name:
                existing.device_name = name
            existing.save(update_fields=["last_seen_at", "device_name"])
    return JsonResponse(license_info(lic))


def _check(lic, device_id, data):
    if lic.revoked:
        return _fail("revoked", 403)
    if not lic.is_active:
        return _fail("expired", 403)
    if not lic.activations.filter(device_id=device_id).update(last_seen_at=timezone.now()):
        return _fail("not_activated", 403)
    return JsonResponse(license_info(lic))


def _deactivate(lic, device_id, data):
    lic.activations.filter(device_id=device_id).delete()
    return JsonResponse({"valid": True, "devices": {"used": lic.activations.count(), "max": lic.max_devices}})


action_view = {"activate": _activate, "check": _check, "deactivate": _deactivate}
activate = _api("activate")
check = _api("check")
deactivate = _api("deactivate")


@login_required
@require_POST
def remove_device(request, pk):
    """Покупатель в кабинете отключает устройство, чтобы активировать ключ на другом."""
    activation = get_object_or_404(LicenseActivation, pk=pk, license__user=request.user)
    activation.delete()
    messages.success(request, _("Устройство «%(name)s» отключено — ключ можно активировать на другом.")
                     % {"name": activation})
    return redirect("accounts:cabinet")
