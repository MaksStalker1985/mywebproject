"""Адреса API для управления сайтом: разделы, списки, формы, действия и загрузка больших файлов."""
import json

from django.core.paginator import Paginator
from django.http import Http404
from django.utils.translation import gettext as _

from dashboard import uploads

from .auth import ApiError, api, write_log
from .models import AdminLog
from .panel import build_post, describe, form_errors, request_data, run
from .sections import SECTIONS, short

PAGE_SIZE = 50
MAX_FORM = 5 * 1024 * 1024  # тексты страниц на трёх языках больше обычного запроса


def _section(request, key):
    section = SECTIONS.get(key)
    if section is None:
        raise Http404
    if section.superuser and not request.user.is_superuser:
        raise ApiError("forbidden", _("Этот раздел доступен только суперпользователю."), 403)
    if section.perm and not request.user.has_perm(section.perm):
        raise ApiError("forbidden", _("Недостаточно прав."), 403)
    return section


def _pk(section, value):
    """Номер записи из адреса. У Paddle вместо номера — режим."""
    if section.pick_form:
        return value
    if not (value.isascii() and value.isdigit() and len(value) < 16):
        raise Http404
    return int(value)


@api("GET")
def sections(request):
    return {"sections": [
        {"key": key, "title": str(s.title), "group": str(s.group), "single": s.items is None}
        for key, s in SECTIONS.items() if s.group and (request.user.is_superuser or not s.superuser)]}


def _row(request, section, obj):
    row = {"id": str(getattr(obj, "pk", "")), "subtitle": "", "image": "", "badges": [], "info": [], "links": [],
           "actions": [], "can_edit": section.edit is not None, "can_delete": section.delete is not None}
    row.update(section.row(request, obj))
    row["title"], row["subtitle"] = str(row["title"]), short(row["subtitle"])
    url = getattr(obj, "get_absolute_url", None)
    row["url"] = request.build_absolute_uri(url()) if url else ""
    return row


@api("GET")
def items(request, key):
    section = _section(request, key)
    if section.items is None:
        raise Http404
    page = Paginator(section.items(request), PAGE_SIZE).get_page(request.GET.get("page"))
    title = str(section.title)
    if section.parent:
        from catalog.models import Product

        title = f"{Product.objects.values_list('title', flat=True).get(pk=request.GET['parent'])} · {title}"
    return {
        "title": title, "note": str(section.note), "chip_key": section.chip_key, "search": str(section.search),
        "chips": [{"value": value, "text": str(text)} for value, text in section.chips],
        "can_create": section.create is not None, "actions": section.actions(request) if section.actions else [],
        "items": [_row(request, section, obj) for obj in page], "page": page.number,
        "pages": page.paginator.num_pages, "total": page.paginator.count,
    }


# --- Формы ---

def _open(request, section, pk):
    """Страница Панели с формой: (страница, параметры, форма, контекст)."""
    if section.items is None:
        view, kwargs = section.edit, {}
    elif pk:
        view = section.edit
        kwargs = {} if section.pick_form else section.view_kwargs(request, _pk(section, pk))
    else:
        view, kwargs = section.create, section.view_kwargs(request)
    if view is None:
        raise Http404
    result = run(request, view, **kwargs)
    return view, kwargs, _pick(section, result.context, pk), result.context


def _pick(section, context, pk):
    form = section.pick_form(context, pk) if section.pick_form else context.get("form")
    if form is None:
        raise Http404
    return form


def _row_title(section, context, pk):
    return next((b["title"] for b in context["blocks"] if b["mode"] == pk), pk)


@api("GET", "POST", max_body=MAX_FORM, multipart=True)
def form(request, key):
    section, pk = _section(request, key), request.GET.get("id", "")
    method = request.method
    data, files = request_data(request) if method == "POST" else ({}, None)
    view, kwargs, bound, context = _open(request, section, pk)
    if method == "GET":
        obj = context.get("object")
        saved = obj is not None and (obj.pk is not None)
        url = obj.get_absolute_url() if saved and hasattr(obj, "get_absolute_url") else ""
        heading = f"{section.title} · {_row_title(section, context, pk)}" if section.pick_form else context.get("heading")
        return {"title": str(heading or obj or section.title), "fields": describe(request, bound),
                "url": request.build_absolute_uri(url) if url else ""}

    post, uploaded, changed = build_post(bound, data, files)
    for name, value in (section.form_post(pk) if section.form_post else {}).items():
        post[name] = value
    result = run(request, view, post, uploaded, **kwargs)
    target = f"{key} {pk}".strip()
    if result.response.status_code != 302:
        problems = form_errors(_pick(section, result.context, pk))
        raise ApiError("invalid", " ".join(problems["form_errors"]) or _("Проверьте отмеченные поля."), 400, **problems)
    obj = getattr(result.view, "object", None)
    new_id = str(obj.pk) if obj is not None and section.items is not None else pk
    # Значения не пишем: среди них бывают реквизиты и ключи
    write_log(request, AdminLog.Action.CONTENT, f"{key} {new_id}".strip() or target, result.ok, ", ".join(changed))
    if not result.ok:
        raise ApiError("rejected", result.errors, 409)
    return {"messages": result.messages or [{"level": "success", "text": _("Сохранено.")}], "id": new_id}


# --- Удаление и действия ---

@api("POST")
def act(request, key):
    section, data = _section(request, key), request.data
    pk, name, text = data.get("id", ""), data.get("action"), data.get("text", "")
    if not all(isinstance(v, str) for v in (pk, name, text)) or len(text) > 5000:
        raise ApiError("invalid_request", _("Неизвестное действие."))
    if name == "remove_record" and section.delete:
        result = run(request, section.delete, {}, **section.view_kwargs(request, _pk(section, pk)))
    else:
        # Выполняются только действия, которые сайт сейчас предлагает для этой записи
        offered = _offered(request, section, pk).get(name) if section.act else None
        if offered is None:
            raise ApiError("rejected", _("Это действие сейчас недоступно. Обновите список."), 409)
        if offered.get("check") and data.get("confirmed") is not True:
            raise ApiError("invalid_request", _("Подтвердите действие."))
        result = section.act(request, pk, name, text.strip())
    if section.log:
        write_log(request, AdminLog.Action.CONTENT, f"{key} {pk}".strip(), result.ok, f"{name} {result.errors}".strip())
    if not result.ok:
        raise ApiError("rejected", result.errors or _("Действие не выполнено."), 409)
    return {"messages": result.messages or [{"level": "success", "text": _("Готово.")}]}


def _offered(request, section, pk):
    if not pk:
        return {a["key"]: a for a in (section.actions(request) if section.actions else [])}
    source = section.items(request)
    if hasattr(source, "filter"):
        if not pk.isascii() or not pk.isdigit() or len(pk) > 15:
            return {}
        source = source.filter(pk=pk)
    for obj in source:
        row = _row(request, section, obj)
        if row["id"] == pk:
            return {a["key"]: a for a in row["actions"]}
    return {}


# --- Загрузка больших файлов по частям (те же правила, что в форме продукта) ---

def _upload(request, view, **kwargs):
    instance = view()
    instance.setup(request, **kwargs)
    response = instance.dispatch(request, **kwargs)
    data = json.loads(response.content)
    if response.status_code >= 400:
        raise ApiError("upload_failed", data.pop("error", ""), response.status_code, **data)
    return data


@api("POST")
def upload_create(request):
    return _upload(request, uploads.UploadCreateView)


@api("GET", "DELETE")
def upload_detail(request, pk):
    return _upload(request, uploads.UploadDetailView, pk=pk)


@api("POST", raw=True)
def upload_chunk(request, pk):
    return _upload(request, uploads.UploadChunkView, pk=pk)
