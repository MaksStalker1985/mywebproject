"""Разделы Панели, которыми управляет программа администратора.

Раздел описывает список, форму и действия; программа рисует их сама, поэтому новый раздел или поле на сайте
появляются в ней без обновления. Всё, что меняет данные, выполняют страницы Панели (см. panel.run)."""
from dataclasses import dataclass, field
from typing import Any, Callable

from django.utils import timezone
from django.utils.formats import date_format
from django.utils.text import Truncator
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from accounts import roles
from dashboard import devices, diskforge, files, licensing, paddle, views

from .panel import run


@dataclass
class Section:
    title: Any
    group: Any = ""                    # пусто — раздел открывается только из другого раздела
    items: Callable = None             # request → записи; None — у раздела одна форма
    row: Callable = None               # (request, запись) → описание строки
    edit: Any = None                   # страницы Панели: изменение, создание, удаление
    create: Any = None
    delete: Any = None
    chip_key: str = ""
    chips: list = field(default_factory=list)
    search: Any = ""
    kwargs: dict = field(default_factory=dict)
    parent: bool = False               # записи принадлежат другой (?parent=…)
    superuser: bool = False
    perm: str = ""                     # право Django, без которого раздел закрыт
    pick_form: Callable = None         # страница с несколькими формами: (контекст, pk) → форма
    form_post: Callable = None         # pk → дополнительные поля отправки
    actions: Callable = None           # request → действия раздела
    act: Callable = None               # (request, pk, действие, текст) → panel.Result
    note: Any = ""
    log: bool = True

    def view_kwargs(self, request, pk=None):
        result = dict(self.kwargs)
        if pk is not None:
            result["pk"] = pk
        elif self.parent:
            result["pk"] = parent_id(request)
        return result


def parent_id(request):
    from .auth import ApiError

    value = request.GET.get("parent", "")
    if not (value.isascii() and value.isdigit() and len(value) < 16):
        raise ApiError("invalid_request", _("Не указан родительский объект."))
    return int(value)


# --- Помощники описания ---

def badge(text, tone=""):
    return {"text": str(text), "tone": tone}


def action(key, text, **extra):
    """extra: danger, primary, confirm (вопрос), check (галочка), input {label, value, multiline}."""
    return {"key": key, "text": str(text), **extra}


def link(text, section, form=False, **query):
    return {"text": str(text), "section": section, "form": form, "query": {k: str(v) for k, v in query.items()}}


def info(*pairs):
    return [{"label": str(label), "value": str(value)} for label, value in pairs if value not in ("", None)]


def when(value):
    if not value:
        return ""
    return date_format(timezone.localtime(value) if timezone.is_aware(value) else value, "d.m.Y H:i")


def published(obj, attr="is_published"):
    return badge(_("опубликовано"), "success") if getattr(obj, attr) else badge(_("скрыто"), "warning")


def image(request, file):
    return request.build_absolute_uri(file.url) if file else ""


def size(value):
    from django.template.defaultfilters import filesizeformat

    return str(filesizeformat(value)).replace("\xa0", " ")


def from_view(view_class):
    """Записи и фильтры — те же, что у списка в Панели."""
    def items(request):
        view = view_class()
        view.setup(request)
        return view.get_queryset()
    return items


def toggle_view(view_class, **kwargs):
    return lambda request, pk, key, text: run(request, view_class, {}, pk=pk, **kwargs)


# --- Каталог ---

def product_row(request, p):
    price = _("Бесплатно") if p.is_free else _("Цена по запросу") if p.price_on_request else f"{p.price:g} {p.currency}"
    return {
        "title": p.title, "subtitle": f"{p.get_kind_display()} · v{p.version} · {price}",
        "image": image(request, p.cover),
        "badges": [published(p)] + ([badge(_("на главной"), "accent")] if p.is_featured else []),
        "info": info((_("Продаж"), p.sales), (_("Скачиваний"), p.download_count), (_("Адрес"), p.slug),
                     (_("Обновлено"), when(p.updated_at))),
        "links": [link(_("Издания и цены"), "editions", parent=p.pk), link(_("Скриншоты"), "screenshots", parent=p.pk),
                  link(_("Разделы для поиска"), "guides", parent=p.pk), link(_("Тестировщики"), "testers", parent=p.pk),
                  link(_("Новость о выпуске"), "news", form=True, release=p.pk)],
    }


def _of_product(name):
    def items(request):
        from django.shortcuts import get_object_or_404

        from catalog.models import Product

        return getattr(get_object_or_404(Product, pk=parent_id(request)), name).all()
    return items


def edition_row(request, e):
    price = f"{e.price:g} {e.product.currency}" if e.price is not None else _("Цена по запросу")
    return {"title": e.display_name, "subtitle": price,
            "badges": [badge(_("продаётся"), "success") if e.is_active else badge(_("не продаётся"), "warning")]
            + ([badge(_("по умолчанию"), "accent")] if e.is_default else [])}


def screenshot_row(request, shot):
    return {"title": shot.caption or _("Скриншот %(n)s") % {"n": shot.pk}, "subtitle": f"{shot.width}×{shot.height}",
            "image": image(request, shot.thumb or shot.image), "picture": image(request, shot.image),
            "actions": [action("up", _("Выше")), action("down", _("Ниже")),
                        action("delete", _("Удалить"), danger=True, confirm=_("Скриншот удалится с сайта и сервера."))]}


def screenshot_act(request, pk, key, text):
    return run(request, views.ScreenshotActionView, {}, pk=pk, action=key)


def tester_items(request):
    from django.shortcuts import get_object_or_404

    from catalog.models import Product

    product = get_object_or_404(Product, pk=parent_id(request))
    return ([("alpha", u) for u in product.alpha_testers.order_by("username")]
            + [("beta", u) for u in product.beta_testers.order_by("username")])


def tester_row(request, item):
    stage, user = item
    return {"id": f"{stage}:{user.pk}", "title": user.username, "subtitle": user.email,
            "badges": [badge(stage, "warning" if stage == "alpha" else "accent")],
            "actions": [action("remove", _("Убрать из тестировщиков"), danger=True)]}


def tester_actions(request):
    who = {"label": _("Имя пользователя или e-mail")}
    return [action("alpha", _("Добавить альфа-тестировщика"), input=who),
            action("beta", _("Добавить бета-тестировщика"), input=who)]


def tester_act(request, pk, key, text):
    if key == "remove":
        stage, _sep, user = str(pk).partition(":")
        post = {"action": "remove", "stage": stage, "user": user if user.isdigit() else 0}
    else:
        post = {"stage": key, "user": text}
    return run(request, views.ProductTestersView, post, pk=parent_id(request))


def file_items(request):
    uploads = [("upload", u) for u in views_uploads()] if request.GET.get("page", "1") in ("", "1") else []
    return uploads + [("file", f) for f in files.list_downloads()]


def views_uploads():
    from catalog.models import Upload

    return Upload.objects.select_related("user").order_by("-updated_at")


def file_row(request, item):
    kind, f = item
    if kind == "upload":
        return {"id": f"upload:{f.pk}", "title": f.filename, "badges": [badge(_("загрузка не завершена"), "warning")],
                "subtitle": _("%(done)s из %(size)s · %(user)s") % {
                    "done": size(f.received), "size": size(f.size), "user": f.user.username},
                "actions": [action("discard", _("Удалить загрузку"), danger=True,
                                   confirm=_("Начатая загрузка прервётся, её часть удалится с сервера."))]}
    used = ", ".join(f"{p.title} ({label})" for p, label in f["used_by"])
    return {"id": f"file:{f['name']}", "title": f["name"], "subtitle": f"{size(f['size'])} · {when(f['modified'])}",
            "badges": [badge(_("используется"), "success") if used else badge(_("не используется"), "warning")],
            "info": info((_("Продукты"), used)),
            "actions": [] if used else [action("delete", _("Удалить файл"), danger=True,
                                               confirm=_("Файл удалится с сервера, вернуть его нельзя."))]}


def file_actions(request):
    result = []
    unused = [f for f in files.list_downloads() if not f["used_by"]]
    if unused:
        result.append(action("delete_unused", _("Удалить неиспользуемые"), danger=True, confirm=_(
            "С сервера удалятся файлы, которые не используются продуктами: %(n)s, %(size)s. Вернуть их нельзя.") % {
            "n": len(unused), "size": size(sum(f["size"] for f in unused))}))
    if files.orphan_parts():
        result.append(action("discard_orphans", _("Удалить временные файлы"), danger=True,
                             confirm=_("Удалятся остатки прерванных загрузок.")))
    return result


def file_act(request, pk, key, text):
    kind, _sep, name = str(pk or "").partition(":")
    post = {"delete": {"action": "delete", "names": [name]}, "discard": {"action": "discard_upload", "upload": name},
            "delete_unused": {"action": "delete_unused"}, "discard_orphans": {"action": "discard_orphans"}}[key]
    return run(request, files.FileListView, post)


def review_row(request, r):
    return {
        "title": f"{'★' * r.rating}{'☆' * (5 - r.rating)}  {r.product.title}",
        "subtitle": f"{r.user.username}: {' '.join(r.text.split())}",
        "badges": [published(r)] + ([badge(_("есть ответ"), "accent")] if r.reply else []),
        "info": info((_("Автор"), r.user.username), (_("Отзыв"), r.text), (_("Ваш ответ"), r.reply),
                     (_("Подтверждённая покупка"), _("да") if r.verified else _("нет")), (_("Создан"), when(r.created_at))),
        "actions": [
            action("reply", _("Изменить ответ") if r.reply else _("Ответить"), primary=True,
                   input={"label": _("Ответ разработчика"), "value": r.reply, "multiline": True, "optional": True}),
            action("toggle", _("Скрыть отзыв") if r.is_published else _("Показать отзыв")),
            action("delete", _("Удалить"), danger=True, confirm=_("Отзыв удалится навсегда."))],
    }


def review_act(request, pk, key, text):
    return run(request, views.ReviewListView, {"review": pk, "action": key, "reply": text})


def sale_items(request):
    from payments.models import Sale

    return Sale.objects.prefetch_related("products")


def _scope(obj):
    return _("все платные продукты") if obj.all_products else ", ".join(p.title for p in obj.products.all())


def sale_row(request, s):
    return {"title": f"{s.title_ru} −{s.percent}%", "subtitle": _scope(s),
            "badges": [badge(_("идёт сейчас"), "success") if s.is_running else badge(_("не идёт"))],
            "info": info((_("Начало"), when(s.starts_at)), (_("Окончание"), when(s.ends_at)))}


def promo_items(request):
    from payments.models import PromoCode

    return PromoCode.objects.prefetch_related("products")


def promo_row(request, c):
    return {"title": f"{c.code} −{c.percent}%", "subtitle": _scope(c),
            "badges": [badge(_("включён"), "success") if c.is_active else badge(_("выключен"), "warning")],
            "info": info((_("Использован"), f"{c.uses} / {c.max_uses or '∞'}"), (_("Действует с"), when(c.starts_at)),
                         (_("Действует до"), when(c.ends_at)), (_("Заметка"), c.note))}


# --- Сайт, новости, форум ---

def page_row(request, p):
    return {"title": p.title_ru, "subtitle": f"/{p.slug}/", "badges": [published(p)],
            "info": info((_("В подвале"), _("да") if p.show_in_footer else _("нет")), (_("Обновлено"), when(p.updated_at)))}


def news_row(request, n):
    return {"title": n.title_ru, "subtitle": f"{n.get_tag_display()} · {when(n.published_at)}",
            "image": image(request, n.image), "badges": [published(n)],
            "info": info((_("Продукт"), n.product.title if n.product else ""), (_("Кратко"), n.excerpt_ru)),
            "links": [link(_("Письмо подписчикам о новости"), "campaigns", form=True, news=n.pk)]}


def subscriber_row(request, s):
    return {"title": s.email, "subtitle": f"{s.language.upper()} · {when(s.created_at)}",
            "badges": [badge(_("подтверждён"), "success") if s.confirmed else badge(_("не подтверждён"), "warning")],
            "info": info((_("Откуда пришёл"), s.source)),
            "actions": [action("delete", _("Удалить подписчика"), danger=True,
                               confirm=_("Адрес удалится из рассылки."))]}


def subscriber_act(request, pk, key, text):
    return run(request, views.SubscriberListView, {"delete": pk})


def campaign_row(request, c):
    from news import campaigns

    remaining, delivered = campaigns.recipients(c).count(), c.delivered
    actions = [action("test", _("Тестовое письмо себе"))]
    if remaining:
        actions.append(action(
            "send", _("Продолжить отправку") if delivered else _("Отправить подписчикам"), primary=True,
            confirm=_("Письмо «%(subject)s» получат подписчики: %(n)s. За один раз уходит до %(batch)s писем.") % {
                "subject": c.subject_ru, "n": remaining, "batch": campaigns.BATCH},
            check=_("Я проверил письмо. Отменить отправку будет нельзя")))
    return {"title": c.subject_ru, "subtitle": when(c.created_at), "actions": actions,
            "badges": [badge(_("отправлено: %(n)s") % {"n": delivered}, "success") if delivered else badge(_("черновик"))],
            "info": info((_("Отправлено"), delivered), (_("Осталось"), remaining), (_("Текст"), c.body_ru),
                         (_("Кнопка"), " ".join(filter(None, [c.button_text_ru, c.button_url]))))}


def campaign_act(request, pk, key, text):
    post = {"test": "1"} if key == "test" else {"send": "1", "confirm": "yes"}
    return run(request, views.CampaignDetailView, post, pk=pk)


def category_row(request, c):
    subs = list(c.subforums.all())
    return {"title": c.title, "subtitle": c.description, "badges": [badge(_("публикаций: %(n)s") % {"n": c.topic_count})],
            "info": info((_("Подтемы"), "\n".join(f"{s.title} ({s.topic_count})" for s in subs))),
            "links": [link(_("Новая подтема"), "subforums", form=True, category=c.pk)]}


def subforum_items(request):
    from django.db.models import Count

    from forum.models import Subforum

    return Subforum.objects.select_related("category").annotate(topic_count=Count("topics")).order_by(
        "category__order", "category__title", "order", "title")


def subforum_row(request, s):
    return {"title": s.title, "subtitle": f"{s.category.title} · {s.description}",
            "badges": [badge(_("публикаций: %(n)s") % {"n": s.topic_count})]}


def topic_row(request, t):
    return {"title": t.title, "subtitle": f"{t.category.title} · {t.author.username} · {when(t.last_activity)}",
            "badges": ([badge(_("закреплена"), "accent")] if t.is_pinned else [])
            + ([badge(_("закрыта"), "warning")] if t.is_locked else []),
            "info": info((_("Сообщений"), t.post_count)),
            "actions": [action("is_pinned", _("Открепить") if t.is_pinned else _("Закрепить")),
                        action("is_locked", _("Открыть тему") if t.is_locked else _("Закрыть тему"))]}


def topic_act(request, pk, key, text):
    return run(request, views.TopicToggleView, {}, pk=pk, field=key)


# --- Лицензии и подписки, оплата ---

def licensing_section(key):
    s = licensing.SECTIONS[key]

    def items(request):
        return s["model"].objects.select_related(*s.get("select", [])).prefetch_related(*s.get("prefetch", [])) \
            if s.get("select") else s["model"].objects.prefetch_related(*s.get("prefetch", []))

    def row(request, obj):
        return {"title": str(obj), "info": info(*((label, fn(obj)) for label, fn in s["columns"])),
                "subtitle": " · ".join(str(fn(obj)) for _label, fn in s["columns"])}

    return Section(s["title"], gettext_lazy("Лицензии и подписки"), items, row, edit=licensing.CatalogFormView,
                   create=licensing.CatalogFormView, delete=licensing.CatalogDeleteView, kwargs={"section": key},
                   note=s["help"])


def diskforge_items(request):
    from diskforge_licensing.models import LicenseOrder

    return LicenseOrder.objects.select_related("issued_license")


def diskforge_row(request, r):
    return {"title": str(r), "subtitle": f"{r.get_edition_display()} · {r.email}",
            "can_edit": not hasattr(r, "issued_license")}


def paddle_items(request):
    return run(request, paddle.PaddleSettingsView).context["blocks"]


def paddle_row(request, b):
    actions = [action("check", _("Проверить")), action("webhook", _("Подключить уведомления"))]
    if b["active"]:
        actions.append(action("disable", _("Отключить режим"), danger=True, confirm=_(
            "Покупатели больше не смогут платить картой через эти ключи.")))
    else:
        live = b["mode"] == "live"
        actions.append(action("enable", _("Включить режим"), primary=True, confirm=_(
            "Покупатели будут платить картой настоящими деньгами.") if live else _(
            "Тестовую оплату картой увидят только администраторы.")))
        if b["keys"].pk:
            actions.append(action("delete", _("Удалить ключи"), danger=True, confirm=_(
                "Ключи удалятся с сайта. В кабинете Paddle они продолжат действовать.")))
    return {"id": b["mode"], "title": b["title"], "subtitle": " ".join(str(p) for p in b["problems"]),
            "badges": [badge(_("работает"), "success") if b["active"] else badge(_("выключен"))],
            "info": info((_("Что не настроено"), "\n".join(str(p) for p in b["problems"]))), "actions": actions}


def paddle_act(request, pk, key, text):
    return run(request, paddle.PaddleSettingsView, {"action": key, "mode": pk})


def paddle_form(context, pk):
    return next((b["form"] for b in context["blocks"] if b["mode"] == pk), None)


def source_items(request):
    context = run(request, views.MarketingView).context
    return list(context["rows"]) + [{"utm_source": src, "subscribers": n} for src, n in context["sub_only"]]


def source_row(request, r):
    name = " / ".join(filter(None, [r["utm_source"], r.get("utm_medium"), r.get("utm_campaign")])) or _("без метки")
    revenue = f"{r['revenue']:.2f} {r['currency']}" if r.get("revenue") is not None else ""
    return {"id": f"{name}|{r.get('currency', '')}", "title": name, "badges": [badge(revenue, "success")] if revenue else [],
            "subtitle": _("Заказов: %(orders)s · подписчиков: %(subs)s") % {
                "orders": r.get("orders", 0), "subs": r["subscribers"]}}


# --- Люди и доступ ---

def user_row(request, u):
    role = roles.get_role(u)
    actions = []
    if not u.is_superuser and u.pk != request.user.pk:
        actions = [action(f"role:{r.key}", _("Перевести в группу «%(role)s»") % {"role": r.display_title},
                          confirm=_("%(user)s получит права группы «%(role)s».") % {
                              "user": u.username, "role": r.display_title})
                   for r in roles.all_roles() if role is None or r.pk != role.pk]
    profile = getattr(u, "profile", None)
    avatar = profile.avatar if profile else None
    if avatar:
        actions.append(action("avatar", _("Удалить аватар"), danger=True, confirm=_("Аватар удалится с сайта.")))
    return {"title": u.username, "subtitle": u.email, "image": image(request, avatar),
            "badges": [badge(role.display_title if role else "—", "accent" if role and role.can_access_dashboard else "")],
            "info": info((_("Покупок"), u.purchases), (_("Зарегистрирован"), when(u.date_joined)),
                         (_("Последний вход"), when(u.last_login))),
            "actions": actions}


def user_act(request, pk, key, text):
    if key == "avatar":
        return run(request, views.UserAvatarDeleteView, {}, pk=pk)
    return run(request, views.UserRoleView, {"role": key.partition(":")[2]}, pk=pk)


def role_row(request, r):
    rights = [str(r._meta.get_field(name).verbose_name) for name in roles.PERMISSIONS if getattr(r, name)]
    return {"title": r.display_title, "subtitle": r.description, "can_delete": r.can_delete,
            "badges": [badge(_("участников: %(n)s") % {"n": r.members})]
            + ([badge(_("по умолчанию"), "accent")] if r.is_default else []),
            "info": info((_("Права"), "\n".join(rights)))}


def device_items(request):
    from .models import AdminDevice

    return devices._visible(AdminDevice.objects.select_related("user"), request.user).filter(revoked_at__isnull=True)


def device_row(request, d):
    this = d.pk == request.admin_device.pk
    return {"title": d.name, "subtitle": f"{d.user.username} · {d.last_ip} · {when(d.last_used_at)}",
            "badges": [badge(_("этот компьютер"), "accent")] if this else [],
            "info": info((_("Вход выполнен"), when(d.created_at))),
            "actions": [] if this else [action("revoke", _("Отключить"), danger=True, confirm=_(
                "Программа на этом компьютере попросит войти заново."))]}


def device_act(request, pk, key, text):
    return run(request, devices.DeviceListView, {"device": pk})


def log_items(request):
    from .models import AdminLog

    return devices._visible(AdminLog.objects.all(), request.user)


def log_row(request, e):
    return {"title": f"{e.get_action_display()} {e.target}".strip(), "subtitle": f"{e.username} · {e.device_name} · {e.ip}",
            "badges": [badge(when(e.created_at), "" if e.ok else "error")], "info": info((_("Подробности"), e.details))}


# --- Список разделов в порядке меню ---

SITE, CATALOG = gettext_lazy("Сайт"), gettext_lazy("Каталог")
NEWS, FORUM = gettext_lazy("Новости и рассылка"), gettext_lazy("Форум")
PAYMENT, PEOPLE = gettext_lazy("Оплата"), gettext_lazy("Люди и доступ")
FIND = gettext_lazy("Поиск")

SECTIONS = {
    "home": Section(gettext_lazy("Главная страница"), SITE, edit=views.HomeSettingsView),
    "site": Section(gettext_lazy("Тексты и картинки сайта"), SITE, edit=views.SiteContentView),
    "pages": Section(gettext_lazy("Страницы"), SITE, from_view(views.PageListView), page_row, views.PageUpdateView,
                     views.PageCreateView, views.PageDeleteView),
    "catalog_texts": Section(gettext_lazy("Тексты каталога"), SITE, edit=views.CatalogTextsView),
    "press": Section(gettext_lazy("Для прессы"), SITE, edit=views.PressKitView),
    "festive": Section(gettext_lazy("Праздничное оформление"), SITE, edit=views.FestiveSettingsView),
    "marketing": Section(gettext_lazy("Продвижение"), SITE, edit=views.MarketingView),
    "sources": Section(gettext_lazy("Источники продаж"), SITE, source_items, source_row, chip_key="days",
                       chips=[("", gettext_lazy("90 дней")), ("30", gettext_lazy("30 дней")), ("365", gettext_lazy("Год"))]),

    "products": Section(gettext_lazy("Игры и ПО"), CATALOG, from_view(views.ProductListView), product_row,
                        views.ProductUpdateView, views.ProductCreateView, views.ProductDeleteView, "kind",
                        [("", gettext_lazy("Все")), ("software", gettext_lazy("Программы")), ("game", gettext_lazy("Игры"))],
                        search=FIND),
    "editions": Section(gettext_lazy("Издания и цены"), "", _of_product("editions"), edition_row,
                        views.ProductEditionUpdateView, views.ProductEditionCreateView, views.ProductEditionDeleteView,
                        parent=True),
    "guides": Section(gettext_lazy("Разделы для поиска"), "", _of_product("topics"),
                      lambda request, t: {"title": t.title, "subtitle": t.summary, "badges": [published(t)]},
                      views.ProductTopicUpdateView, views.ProductTopicCreateView, views.ProductTopicDeleteView,
                      parent=True),
    "screenshots": Section(gettext_lazy("Скриншоты"), "", _of_product("images"), screenshot_row, act=screenshot_act,
                           parent=True, note=gettext_lazy("Новые скриншоты добавляются в форме продукта.")),
    "testers": Section(gettext_lazy("Тестировщики"), "", tester_items, tester_row, actions=tester_actions,
                       act=tester_act, parent=True),
    "files": Section(gettext_lazy("Файлы"), CATALOG, file_items, file_row, actions=file_actions, act=file_act),
    "reviews": Section(gettext_lazy("Отзывы"), CATALOG, from_view(views.ReviewListView), review_row, act=review_act,
                       chip_key="hidden", chips=[("", gettext_lazy("Все")), ("1", gettext_lazy("Скрытые"))]),
    "sales": Section(gettext_lazy("Распродажи"), CATALOG, sale_items, sale_row, views.SaleUpdateView,
                     views.SaleCreateView, views.SaleDeleteView),
    "promos": Section(gettext_lazy("Промокоды"), CATALOG, promo_items, promo_row, views.PromoUpdateView,
                      views.PromoCreateView, views.PromoDeleteView),

    "news": Section(gettext_lazy("Новости"), NEWS, from_view(views.NewsListView), news_row, views.NewsUpdateView,
                    views.NewsCreateView, views.NewsDeleteView),
    "campaigns": Section(gettext_lazy("Письма подписчикам"), NEWS, from_view(views.CampaignListView), campaign_row,
                         views.CampaignUpdateView, views.CampaignCreateView, views.CampaignDeleteView, act=campaign_act),
    "subscribers": Section(gettext_lazy("Подписчики"), NEWS, from_view(views.SubscriberListView), subscriber_row,
                           act=subscriber_act, search=FIND),

    "categories": Section(gettext_lazy("Главные темы"), FORUM, from_view(views.CategoryListView), category_row,
                          views.CategoryUpdateView, views.CategoryCreateView, views.CategoryDeleteView,
                          note=gettext_lazy("Вместе с темой удаляются её подтемы и публикации.")),
    "subforums": Section(gettext_lazy("Подтемы"), FORUM, subforum_items, subforum_row, views.SubforumUpdateView,
                         views.SubforumCreateView, views.SubforumDeleteView,
                         note=gettext_lazy("Вместе с подтемой удаляются её публикации.")),
    "topics": Section(gettext_lazy("Публикации форума"), FORUM, from_view(views.TopicListView), topic_row,
                      delete=views.TopicDeleteView, act=topic_act),

    **{key: licensing_section(key) for key in licensing.SECTIONS},

    "payment_methods": Section(gettext_lazy("Способы оплаты и валюта"), PAYMENT, edit=views.PaymentMethodsView),
    "invoice_settings": Section(gettext_lazy("Счета и Payoneer"), PAYMENT, edit=views.InvoiceSettingsView),
    "paddle": Section(gettext_lazy("Подключение Paddle"), PAYMENT, paddle_items, paddle_row, paddle.PaddleSettingsView,
                      superuser=True, pick_form=paddle_form, act=paddle_act,
                      form_post=lambda pk: {"action": "save", "mode": pk}),

    # Список и выдача — на странице «Лицензии DiskForge» программы, здесь — форма заказа
    "diskforge": Section(gettext_lazy("Заказы DiskForge"), "", diskforge_items, diskforge_row,
                         diskforge.LicenseOrderFormView, diskforge.LicenseOrderFormView,
                         perm="diskforge_licensing.change_licenseorder"),

    "users": Section(gettext_lazy("Пользователи"), PEOPLE, from_view(views.UserListView), user_row, act=user_act,
                     search=gettext_lazy("Имя или e-mail")),
    "roles": Section(gettext_lazy("Группы и доступ"), PEOPLE, from_view(views.RoleListView), role_row,
                     views.RoleUpdateView, views.RoleCreateView, views.RoleDeleteView,
                     note=gettext_lazy("Участники удалённой группы переходят в группу по умолчанию.")),
    "devices": Section(gettext_lazy("Компьютеры с программой"), PEOPLE, device_items, device_row, act=device_act,
                       log=False),
    "log": Section(gettext_lazy("Журнал действий"), PEOPLE, log_items, log_row),
}


def short(text, limit=160):
    return Truncator(" ".join(str(text).split())).chars(limit)
