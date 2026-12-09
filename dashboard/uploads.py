"""Загрузка больших файлов по частям с возобновлением.

Браузер (static/js/chunked-upload.js) режет файл на части по chunk_size и отправляет несколько
частей одновременно (в одном потоке TCP скорость упирается в задержку сети). Каждая часть — короткий
запрос, поэтому нет упора в таймауты nginx/gunicorn и лимит размера тела, а при обрыве связи
загрузка продолжается: заново отправляются только непринятые части.

    POST   /manage/uploads/                 {"filename", "size"} → {"id", "chunk_size", "received", "parts"}
    GET    /manage/uploads/<id>/            → {"received", "size", "chunk_size", "parts"}  (для продолжения)
    POST   /manage/uploads/<id>/chunk/      тело — байты части, заголовок X-Upload-Offset (кратен chunk_size)
    DELETE /manage/uploads/<id>/            отмена

Готовый файл привязывается к продукту при сохранении формы (поле upload_id в ProductForm).
"""
import json
import os
import shutil
from datetime import timedelta

from django.conf import settings
from django.core.files.storage import default_storage
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.text import get_valid_filename
from django.utils.translation import gettext as _
from django.views import View

from catalog.models import Upload

from .views import StaffRequiredMixin

READ_BLOCK = 1024 * 1024
STALE_AFTER = timedelta(days=2)


def _error(message, status=400, **extra):
    return JsonResponse({"error": message, **extra}, status=status)


def _cleanup_stale():
    """Удаляет брошенные незавершённые загрузки (закрыли вкладку и не вернулись)."""
    for upload in Upload.objects.filter(updated_at__lt=timezone.now() - STALE_AFTER):
        upload.discard()


class UploadCreateView(StaffRequiredMixin, View):
    def post(self, request):
        try:
            data = json.loads(request.body or b"{}")
            size = int(data.get("size", -1))
        except (ValueError, TypeError):
            return _error(_("Некорректный запрос."))
        filename = get_valid_filename(os.path.basename(str(data.get("filename", ""))))[:200]
        if not filename or size <= 0:
            return _error(_("Некорректный запрос."))
        if size > settings.UPLOAD_MAX_SIZE:
            return _error(_("Файл слишком большой: максимум %(gb)s ГБ.") % {"gb": settings.UPLOAD_MAX_SIZE // 1024 ** 3},
                          status=413)
        _cleanup_stale()
        tmp_dir = os.path.join(settings.MEDIA_ROOT, "uploads")
        os.makedirs(tmp_dir, exist_ok=True)
        # Файл копится во временной папке и потом переносится в downloads/ — нужен запас на диске
        if shutil.disk_usage(tmp_dir).free < size + 512 * 1024 * 1024:
            return _error(_("На сервере недостаточно свободного места для этого файла."), status=507)
        upload = Upload.objects.create(user=request.user, filename=filename, size=size,
                                       chunk_size=settings.UPLOAD_CHUNK_SIZE)
        # Файл сразу нужного размера (на Linux — разреженный, место занимается по мере записи):
        # части пишутся каждая на своё место, в любом порядке
        with open(upload.temp_path, "wb") as out:
            out.truncate(size)
        return JsonResponse(_state(upload), status=201)


def _state(upload):
    return {"id": str(upload.pk), "received": upload.received, "size": upload.size,
            "chunk_size": upload.chunk_size, "parts": sorted(upload.parts), "complete": upload.is_complete}


class UploadDetailView(StaffRequiredMixin, View):
    def get(self, request, pk):
        upload = get_object_or_404(Upload, pk=pk, user=request.user)
        if not upload.temp_path.exists():
            upload.discard()
            return _error(_("Загрузка не найдена на сервере — выберите файл ещё раз."), status=404)
        return JsonResponse(_state(upload))

    def delete(self, request, pk):
        get_object_or_404(Upload, pk=pk, user=request.user).discard()
        return JsonResponse({"deleted": True})


class UploadChunkView(StaffRequiredMixin, View):
    def post(self, request, pk):
        try:
            offset = int(request.headers.get("X-Upload-Offset", ""))
            length = int(request.headers.get("Content-Length", ""))
        except ValueError:
            return _error(_("Некорректный запрос."))
        upload = get_object_or_404(Upload, pk=pk, user=request.user)
        if offset < 0 or offset % upload.chunk_size or offset >= upload.size:
            return _error(_("Неверное смещение."), status=409, **_state(upload))
        index = offset // upload.chunk_size
        if length != upload.part_length(index):
            return _error(_("Некорректный размер части."))
        if index in upload.parts:
            # Повтор уже принятой части (ответ потерялся) — ничего не пишем
            return JsonResponse(_state(upload))
        if not upload.temp_path.exists():
            return _error(_("Загрузка не найдена на сервере — выберите файл ещё раз."), status=404)
        # Пишем без блокировки: у каждой части своё место в файле, параллельные запросы не мешают друг другу
        written = 0
        with open(upload.temp_path, "r+b") as out:
            out.seek(offset)
            while written < length:
                block = request.read(min(READ_BLOCK, length - written))
                if not block:
                    break
                out.write(block)
                written += len(block)
            out.flush()
            os.fsync(out.fileno())
        if written != length:
            # Соединение оборвалось посреди части: она не засчитывается, браузер повторит
            return _error(_("Часть получена не полностью."), status=400, **_state(upload))
        with transaction.atomic():
            upload = get_object_or_404(Upload.objects.select_for_update(), pk=pk, user=request.user)
            parts = set(upload.parts)
            parts.add(index)
            upload.parts = sorted(parts)
            upload.received = upload.bytes_in(parts)
            upload.save(update_fields=["parts", "received", "updated_at"])
        return JsonResponse(_state(upload))


def attach_upload(upload, obj):
    """Переносит собранный файл в downloads/ (на том же диске — мгновенно) и привязывает к продукту
    или сборке для ОС (поле file). Старый файл удаляется, если им больше никто не пользуется."""
    from catalog.models import Product, ProductBuild, file_in_use

    old = obj.file.name if obj.file else ""
    desired = f"downloads/{upload.filename}"
    users = Product.objects.filter(file=old).count() + ProductBuild.objects.filter(file=old).count() if old else 0
    if old == desired and users <= 1:
        # Новая версия с тем же именем заменяет старую на месте: имя остаётся без суффикса,
        # и ссылки вида /downloads/<slug>/<имя> (манифест обновлений) не меняются
        name = desired
    else:
        name = default_storage.get_available_name(desired)
    target = os.path.join(settings.MEDIA_ROOT, name)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    os.replace(upload.temp_path, target)
    os.chmod(target, 0o640)
    obj.file.name = name
    if obj.pk:
        obj.save(update_fields=["file"])
    else:
        obj.save()
    upload.delete()
    if old and old != name and not file_in_use(old):
        default_storage.delete(old)
    return name
