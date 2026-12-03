"""Файлы для скачивания на сервере: какие используются продуктами, а какие остались от старых версий.

Страница Панели «Файлы» показывает папку MEDIA_ROOT/downloads и незавершённые загрузки; неиспользуемые
файлы можно удалить. Файлы, к которым привязан продукт или сборка, здесь не удаляются — их меняют
или очищают в форме продукта.
"""
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect
from django.template.defaultfilters import filesizeformat
from django.utils.translation import gettext as _
from django.views.generic import TemplateView

from catalog.models import Product, ProductBuild, Upload

from .views import StaffRequiredMixin


def _norm(name):
    return (name or "").replace("\\", "/")


def downloads_dir():
    return Path(settings.MEDIA_ROOT) / "downloads"


def used_files():
    """Имя файла (downloads/…) → список (продукт, что это за файл)."""
    used = {}
    for p in Product.objects.exclude(file=""):
        used.setdefault(_norm(p.file.name), []).append((p, _("основной файл")))
    for b in ProductBuild.objects.select_related("product"):
        label = f"{b.get_edition_display()} · {b.get_os_display()}"
        used.setdefault(_norm(b.file.name), []).append((b.product, label))
    return used


def list_downloads():
    used = used_files()
    entries = []
    folder = downloads_dir()
    if folder.is_dir():
        for entry in os.scandir(folder):
            if not entry.is_file():
                continue
            st = entry.stat()
            entries.append({
                "name": entry.name, "size": st.st_size,
                "modified": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc),
                "used_by": used.get(f"downloads/{entry.name}", []),
            })
    # Сначала неиспользуемые (их и ищут), внутри — новые выше
    entries.sort(key=lambda e: e["modified"], reverse=True)
    entries.sort(key=lambda e: bool(e["used_by"]))
    return entries


def orphan_parts():
    """Временные файлы загрузок, для которых нет записи (например, после сбоя)."""
    folder = Path(settings.MEDIA_ROOT) / "uploads"
    if not folder.is_dir():
        return []
    known = {f"{pk}.part" for pk in Upload.objects.values_list("pk", flat=True)}
    return [p for p in folder.glob("*.part") if p.name not in known]


class FileListView(StaffRequiredMixin, TemplateView):
    template_name = "dashboard/files.html"

    def get_context_data(self, **kwargs):
        files = list_downloads()
        unused = [f for f in files if not f["used_by"]]
        uploads = list(Upload.objects.select_related("user").order_by("-updated_at"))
        orphans = orphan_parts()
        disk = None
        try:
            disk = shutil.disk_usage(settings.MEDIA_ROOT)
        except OSError:
            pass
        return super().get_context_data(
            files=files, unused_count=len(unused), unused_size=sum(f["size"] for f in unused),
            used_size=sum(f["size"] for f in files if f["used_by"]),
            uploads=uploads, orphan_count=len(orphans), orphan_size=sum(p.stat().st_size for p in orphans),
            disk=disk, **kwargs)

    def post(self, request):
        action = request.POST.get("action")
        if action in ("delete", "delete_unused"):
            used = used_files()
            folder = downloads_dir()
            if action == "delete":
                names = request.POST.getlist("names")
            else:
                names = [f["name"] for f in list_downloads() if not f["used_by"]]
            deleted, freed, skipped = 0, 0, 0
            for name in names:
                # Только имена файлов из папки downloads — никаких путей
                if not name or name != os.path.basename(name) or name.startswith(".") or "\\" in name:
                    continue
                path = folder / name
                if not path.is_file():
                    continue
                if f"downloads/{name}" in used:
                    skipped += 1
                    continue
                size = path.stat().st_size
                path.unlink()
                deleted += 1
                freed += size
            if deleted:
                messages.success(request, _("Удалено файлов: %(count)s, освобождено %(size)s.")
                                 % {"count": deleted, "size": filesizeformat(freed)})
            if skipped:
                messages.warning(request, _("Файлы, которые используются продуктами, не удалены: %(count)s. "
                                            "Замените или очистите их в форме продукта.") % {"count": skipped})
            if not deleted and not skipped:
                messages.info(request, _("Не выбрано ни одного файла."))
        elif action == "discard_upload":
            try:
                upload = Upload.objects.filter(pk=uuid.UUID(request.POST.get("upload", ""))).first()
            except ValueError:
                upload = None
            if upload is not None:
                upload.discard()
                messages.success(request, _("Незавершённая загрузка удалена."))
        elif action == "discard_orphans":
            parts = orphan_parts()
            for p in parts:
                p.unlink(missing_ok=True)
            messages.success(request, _("Удалено временных файлов: %(count)s.") % {"count": len(parts)})
        return redirect("dashboard:files")
