"""Панель управления через API: программа получает описание форм и отправляет их, а проверяют и сохраняют
данные те же классы страниц Панели (dashboard) — правила, сообщения и права всегда совпадают."""
import json
import re

from django import forms
from django.contrib.messages.storage.base import BaseStorage
from django.db.models import ProtectedError
from django.http import QueryDict
from django.utils.datastructures import MultiValueDict
from django.utils.html import strip_tags
from django.utils.translation import gettext as _

from core.images import MultipleImageField

from .auth import ApiError

LANG_SUFFIX = re.compile(r"^(.+)_(ru|en|uk)$")


class _Messages(BaseStorage):
    """Сообщения Панели не показываются на странице, а возвращаются в ответе."""

    def _get(self, *args, **kwargs):
        return [], True

    def _store(self, messages, response, *args, **kwargs):
        return []


class Result:
    def __init__(self, view, response, messages):
        self.view, self.response = view, response
        self.messages = [{"level": m.level_tag, "text": str(m)} for m in messages]

    @property
    def ok(self):
        return self.response.status_code == 302 and not any(m["level"] == "error" for m in self.messages)

    @property
    def errors(self):
        return " ".join(m["text"] for m in self.messages if m["level"] == "error")

    @property
    def context(self):
        return getattr(self.response, "context_data", None) or {}


def run(request, view_class, post=None, files=None, **kwargs):
    """Выполняет страницу Панели от имени пользователя программы. post=None — открыть, иначе — отправить форму."""
    request._messages = storage = _Messages(request)
    request.method = "GET" if post is None else "POST"
    if not isinstance(post, QueryDict):
        data = QueryDict(mutable=True)
        for name, value in (post or {}).items():
            data.setlist(name, [str(v) for v in value] if isinstance(value, (list, tuple)) else [str(value)])
        post = data
    request._post, request._files = post, files if files is not None else MultiValueDict()
    view = view_class()
    view.setup(request, **kwargs)
    try:
        response = view.dispatch(request, **kwargs)
    except ProtectedError:
        raise ApiError("rejected", _("Удалить нельзя: запись используется в других разделах или заказах."), 409) \
            from None
    return Result(view, response, storage._queued_messages)


# --- Описание формы ---

def _value(bf):
    """Значение поля так, как его отправил бы браузер."""
    widget, value = bf.field.widget, bf.value()
    if isinstance(widget, forms.CheckboxInput):
        return bool(value)
    if isinstance(widget, forms.widgets.ChoiceWidget):
        values = [v for v in widget.format_value(value)]
        return values if widget.allow_multiple_selected else (values[0] if values else "")
    value = widget.format_value(value)
    return "" if value is None else str(value)


def _choices(field):
    result = []
    for value, label in field.widget.choices:
        for v, text in (label if isinstance(label, (list, tuple)) else [(value, label)]):
            # «---------» у необязательного выбора
            result.append({"value": str(v), "text": "—" if v in ("", None) and str(text).startswith("---") else str(text)})
    return result


def _is_file(bf):
    return isinstance(bf.field.widget, forms.FileInput)


def _kind(bf, uploads):
    field, widget = bf.field, bf.field.widget
    if _is_file(bf):
        if isinstance(field, MultipleImageField):
            return "images"
        if isinstance(field, forms.ImageField):
            return "image"
        return "upload" if bf.name in uploads else "file"
    for cls, kind in ((forms.PasswordInput, "password"), (forms.CheckboxInput, "bool"), (forms.Textarea, "textarea"),
                      (forms.DateTimeInput, "datetime"), (forms.DateInput, "date"), (forms.NumberInput, "number")):
        if isinstance(widget, cls):
            return kind
    if isinstance(widget, forms.widgets.ChoiceWidget):
        return "multi" if widget.allow_multiple_selected else "choice"
    return "text"


def _uploads(form):
    """Поле файла → скрытое поле с номером загрузки по частям."""
    return {f.widget.attrs["data-upload-for"]: name for name, f in form.fields.items()
            if "data-upload-for" in f.widget.attrs}


def describe(request, form):
    uploads, groups, result = _uploads(form), getattr(form, "groups", {}), []
    for bf in form:
        if bf.is_hidden:
            continue
        name, field = bf.name, bf.field
        match = LANG_SUFFIX.match(name)
        if match and f"{match[1]}_en" in form.fields:
            lang = match[2]
        else:
            lang = "ru" if f"{name}_en" in form.fields else ""
        group = str(groups.get(name, ""))
        item = {"name": name, "type": _kind(bf, uploads), "label": str(bf.label).removeprefix(f"{group} · "),
                "help": strip_tags(str(field.help_text or "")), "required": field.required, "lang": lang,
                "group": group, "readonly": field.disabled}
        if _is_file(bf):
            current = bf.initial if getattr(bf.initial, "name", "") else None
            item["file"] = current.name.rsplit("/", 1)[-1] if current else ""
            item["clearable"] = bool(current and not field.required
                                     and isinstance(field.widget, forms.ClearableFileInput))
            # Адрес отдаём только у картинок: установочные файлы с сервера напрямую не скачиваются
            item["url"] = request.build_absolute_uri(current.url) if current and item["type"] == "image" else ""
            item["upload_field"] = uploads.get(name, "")
            item["max_files"] = getattr(field, "max_files", 1)
        elif item["type"] == "password":
            saved = getattr(getattr(form, "keys", None), name, "")
            item["value"] = ""
            item["placeholder"] = _("Сохранён. Оставьте пустым, чтобы не менять.") if saved else ""
        else:
            value = _value(bf)
            item["value"] = value.replace("\r\n", "\n") if isinstance(value, str) else value
            if item["type"] in ("choice", "multi"):
                item["choices"] = _choices(field)
            if limit := getattr(field, "max_length", None):
                item["max_length"] = limit
        result.append(item)
    return result


# --- Отправка формы ---

def _normal(value):
    return value.replace("\r\n", "\n") if isinstance(value, str) else \
        sorted(value) if isinstance(value, list) else value


def _check_type(bf, value):
    if isinstance(bf.field.widget, forms.CheckboxInput):
        return isinstance(value, bool)
    if isinstance(bf.field.widget, forms.widgets.ChoiceWidget) and bf.field.widget.allow_multiple_selected:
        return isinstance(value, list) and all(isinstance(v, str) for v in value)
    return isinstance(value, str)


def _object(data, name, kind=dict):
    value = data.get(name, kind())
    if not isinstance(value, kind):
        raise ApiError("invalid_request", _("Неверное значение поля «%(name)s».") % {"name": name})
    return value


def build_post(form, data, files):
    """Полная форма для Панели: сохранённые значения и поверх них — только изменённые в программе поля.
    original — что администратор видел: если поле с тех пор изменили на сайте, чужая правка не затирается.
    Возвращает (данные, файлы, изменённые поля)."""
    values, original, clear = _object(data, "values"), _object(data, "original"), _object(data, "clear", list)
    uploads = _uploads(form)
    hidden = set(uploads.values())
    fields = {bf.name: bf for bf in form}
    changed = set(values) | set(files) | {c for c in clear if isinstance(c, str)}
    if unknown := changed - set(fields):
        raise ApiError("invalid_request", _("Неизвестное поле: %(name)s.") % {"name": ", ".join(sorted(unknown))})
    stale, post, uploaded = [], QueryDict(mutable=True), MultiValueDict()
    for name, bf in fields.items():
        if _is_file(bf):
            if name in files:
                uploaded.setlist(bf.html_name, files.getlist(name))
            elif name in clear:
                post[bf.field.widget.clear_checkbox_name(bf.html_name)] = "on"
            continue
        current = "" if name in hidden or isinstance(bf.field.widget, forms.PasswordInput) else _value(bf)
        value = current
        if name in values:
            value = values[name]
            if not _check_type(bf, value):
                raise ApiError("invalid_request", _("Неверное значение поля «%(name)s».") % {"name": name})
            if name in original and _normal(original[name]) != _normal(current) and _normal(value) != _normal(current):
                stale.append(str(bf.label))
        if value is True:
            post[bf.html_name] = "on"
        elif isinstance(value, list):
            post.setlist(bf.html_name, value)
        elif value is not False:
            post[bf.html_name] = value
    if stale:
        raise ApiError("stale", _("Пока форма была открыта, эти поля изменили на сайте: %(names)s. Откройте форму "
                                  "заново и повторите правку.") % {"names": ", ".join(stale)}, 409)
    return post, uploaded, sorted(changed)


def form_errors(form):
    """Ошибки формы: общие и по полям. Ошибка скрытого поля загрузки показывается у самого файла."""
    owners = {hidden: name for name, hidden in _uploads(form).items()}
    fields = {}
    for name, errors in form.errors.items():
        fields.setdefault(owners.get(name, name), []).extend(str(e) for e in errors)
    general = fields.pop("__all__", [])
    return {"form_errors": general, "errors": fields}


def request_data(request):
    """Данные формы: JSON или multipart (картинки + поле data с JSON)."""
    if request.content_type != "multipart/form-data":
        return request.data, MultiValueDict()
    try:
        data = json.loads(request.POST.get("data") or "{}")
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise ApiError("invalid_request", _("Не удалось разобрать запрос."))
    return data, request.FILES
