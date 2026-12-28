import logging

from django.conf import settings
from django.contrib import messages
from django.core.mail import EmailMessage
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import cache_page
from django.utils.translation import gettext as _

from catalog.models import Product

from .forms import ContactForm
from .models import ContactMessage, HomeSettings, Page, PressKitSettings

log = logging.getLogger(__name__)


def _home_content():
    """Тексты и настройки главной: из Панели, а где пусто — стандартные (на языке посетителя)."""
    from django.urls import reverse

    s = HomeSettings.load()
    return {
        "announcement": s.text("announcement"),
        "announcement_url": s.announcement_url,
        "eyebrow": s.text("eyebrow", _("Профессиональные программы и симуляторы")),
        "title": s.text("title", _("Надёжные программы.\nЖивые миры.")),
        "lead": s.text("lead", _("Инструменты для резервного копирования, восстановления и клонирования дисков.\n"
                                 "Открытый морской мир с конструктором собственных кораблей.")),
        "button1": s.text("button1", _("Смотреть продукты")),
        "button1_url": s.button1_url or reverse("catalog:list"),
        # Вторая кнопка (например, видеообзор) — только если задана ссылка
        "button2": s.text("button2", _("Смотреть обзор")) if s.button2_url else "",
        "button2_url": s.button2_url,
        "hero_image": s.hero_image,
        "featured_title": s.text("featured_title", _("Наши продукты")),
        "show_stats": s.show_stats,
        "show_featured": s.show_featured,
        "show_latest": s.show_latest,
        "show_forum": s.show_forum,
    }


def home(request):
    from news.models import News
    from payments.providers import card_provider_problems

    published = Product.objects.filter(is_published=True).prefetch_related("builds")
    # Блок продуктов: отмеченные «рекомендуемые», а если таких нет — последние опубликованные
    products = list(published.filter(is_featured=True)[:4]) or list(published[:4])
    # Сначала программы, потом игры (как в макете: окно программы крупно, игра — рядом)
    products.sort(key=lambda p: p.kind != Product.Kind.SOFTWARE)
    news_items = list(News.objects.published().select_related("product")[:2])
    context = {
        "home": _home_content(),
        "products": products,
        # Картинка главного блока, пока своя не загружена: обложки продуктов (окно программы + игра)
        "hero_shots": [p.cover for p in products if p.cover][:2],
        "news_items": news_items,
        # Пока новостей нет — последние выпуски продуктов
        "product_updates": [] if news_items else list(published.order_by("-updated_at")[:2]),
        "paddle": settings.PAYMENTS_PROVIDER == "paddle" and not card_provider_problems(),
    }
    return render(request, "core/home.html", context)


def contact(request):
    initial = {}
    if request.user.is_authenticated:
        initial = {"name": request.user.get_full_name() or request.user.username, "email": request.user.email}
    if "product" in request.GET:
        initial["product"] = request.GET["product"]
    if request.GET.get("topic") in ContactMessage.Topic.values:
        initial["topic"] = request.GET["topic"]
        if request.GET["topic"] == ContactMessage.Topic.PAYMENT:
            initial["message"] = _("Здравствуйте! Хочу купить этот продукт. Подскажите, пожалуйста, как можно оплатить: ")
        elif request.GET["topic"] == ContactMessage.Topic.TESTING:
            initial["message"] = _("Здравствуйте! Хочу участвовать в тестировании этого продукта. "
                                   "Моё имя пользователя на сайте: %(username)s") % {
                "username": request.user.username if request.user.is_authenticated else ""}
        elif request.GET["topic"] == ContactMessage.Topic.PRESS:
            initial["message"] = _("Здравствуйте! Я готовлю обзор. Издание или канал: \nАудитория: \n"
                                   "Нужен ключ для продукта: ")
        elif request.GET["topic"] == ContactMessage.Topic.CORPORATE:
            from catalog.models import ProductEdition

            edition = ProductEdition.objects.filter(pk=request.GET.get("edition") or 0,
                                                    product_id=request.GET.get("product") or 0).first()
            initial["message"] = _("Здравствуйте! Нам нужны лицензии для компании.\n"
                                   "Компания: \nСтрана: \nИздание: %(edition)s\nКоличество лицензий (компьютеров): \n"
                                   "Нужен договор или счёт на компанию: \nКомментарий: ") % {
                "edition": edition.loc_name if edition else ""}

    form = ContactForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        msg = form.save()
        # «Ответить» в почте сразу пишет посетителю. Сообщение уже сохранено (Панель → Обращения),
        # поэтому ошибку почты посетителю не показываем, но пишем в журнал: journalctl -u django-site
        try:
            EmailMessage(
                subject=f"[TechVault] {msg.get_topic_display()} — {msg.name}",
                body=f"{msg.message}\n\n{msg.name} <{msg.email}>\n{msg.product or ''}",
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=[settings.NOTIFY_EMAIL],
                reply_to=[msg.email],
            ).send()
        except Exception:
            log.exception("Не удалось отправить письмо из формы связи на %s", settings.NOTIFY_EMAIL)
        messages.success(request, _("Спасибо! Ваше сообщение отправлено, мы ответим в ближайшее время."))
        return redirect("core:contact")
    return render(request, "core/contact.html", {"form": form, "contact_email": settings.CONTACT_EMAIL})


def _published_products():
    """Опубликованные продукты: сначала программы, потом игры (как на главной)."""
    products = list(Product.objects.filter(is_published=True).prefetch_related("builds", "images"))
    products.sort(key=lambda p: (p.kind != Product.Kind.SOFTWARE, p.title.lower()))
    return products


def pricing(request):
    """Цены: все платные продукты с условиями лицензий и кнопкой покупки, затем бесплатные."""
    from payments import pricing
    from payments.models import InvoiceSettings
    from payments.views import corporate_url
    from payments.providers import card_checkout_available

    paid, free = [], []
    for p in _published_products():
        if p.is_free:
            free.append(p)
            continue
        p.pay = p.payment_options()
        p.owned = p.is_owned_by(request.user)
        p.buyable = p.has_downloads and not p.owned and any(p.pay.values())
        p.edition_list = pricing.edition_quotes(p, request)
        if p.edition_list and p.owned and p.is_purchased_by(request.user):
            # Купленное издание отмечаем, остальные можно докупить
            mine = p.purchased_edition_ids(request.user)
            p.edition_list = [(e, q, e.pk in mine) for e, q in p.edition_list]
            p.buyable = p.has_downloads and any(q and not own for e, q, own in p.edition_list) and any(p.pay.values())
        else:
            p.edition_list = [(e, q, False) for e, q in p.edition_list]
        if p.corporate_orders:
            p.corporate_url = corporate_url(p)
        paid.append(p)
    methods = {key: any(p.pay[key] for p in paid) for key in ("card", "invoice", "contact")}
    from catalog.models import ProductBundle

    return render(request, "core/pricing.html", {
        "paid": paid,
        "bundles": ProductBundle.objects.filter(is_published=True).prefetch_related("products"),
        "free": free,
        "methods": methods,
        # Для блока «Безопасная оплата» (общий шаблон catalog/_pay_chips.html)
        "card_enabled": methods["card"] and card_checkout_available(),
        "invoices_enabled": methods["invoice"] and InvoiceSettings.accepting(),
        "has_trial": any(p.is_shareware or p.has_demo for p in paid),
    })


def _press_settings():
    kit = PressKitSettings.load()
    if not kit.enabled:
        raise Http404
    return kit


def press(request):
    """Пресс-кит для журналистов и блогеров: о разработчике, логотипы, обложки, снимки экрана, факты."""
    kit = _press_settings()
    return render(request, "core/press.html", {
        "kit": kit,
        "press_email": kit.press_email or settings.CONTACT_EMAIL,
        "products": _published_products(),
    })


def _fact_sheet(request, product):
    """Текстовая справка о продукте для архива пресс-кита (на языке посетителя)."""
    lines = [product.title, "=" * len(product.title), "", product.loc_short_description, ""]
    facts = [
        (_("Разработчик"), product.developer or "TechVault"),
        (_("Тип"), product.get_kind_display()),
        (_("Жанр / категория"), product.genre),
        (_("Платформа"), product.get_platform_display()),
        (_("Версия"), product.version),
        (_("Цена"), _("Цена по запросу") if product.price_on_request else
         _("Бесплатно") if product.is_free else f"{product.price:g} {product.currency}"),
        (_("Страница"), request.build_absolute_uri(product.get_absolute_url())),
    ]
    lines += [f"{label}: {value}" for label, value in facts if value]
    if product.feature_list:
        lines += ["", _("Главные возможности") + ":"] + [f"- {f}" for f in product.feature_list]
    description = product.loc_description.strip()
    if description:
        lines += ["", description]
    return "\n".join(lines) + "\n"


def press_pack(request, slug):
    """ZIP с материалами продукта: обложка, снимки экрана (оригиналы) и текстовая справка."""
    import os
    import tempfile
    import zipfile

    _press_settings()
    product = get_object_or_404(Product, slug=slug, is_published=True)
    spool = tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024)
    with zipfile.ZipFile(spool, "w") as zf:
        zf.writestr("factsheet.txt", _fact_sheet(request, product).encode("utf-8"), zipfile.ZIP_DEFLATED)
        files = [("cover", product.cover)] if product.cover else []
        files += [(f"screenshots/{i:02d}", img.image) for i, img in enumerate(product.images.all(), 1) if img.image]
        for name, field in files:
            try:
                with field.open("rb") as src:
                    # Картинки уже сжаты — кладём как есть
                    zf.writestr(name + os.path.splitext(field.name)[1].lower(), src.read(), zipfile.ZIP_STORED)
            except FileNotFoundError:
                log.warning("Пресс-кит %s: нет файла %s", product.slug, field.name)
    spool.seek(0)
    return FileResponse(spool, as_attachment=True, filename=f"{product.slug}-press-kit.zip",
                        content_type="application/zip")


def page(request, slug):
    """Информационная страница: условия, конфиденциальность, возвраты и т.п."""
    obj = get_object_or_404(Page, slug=slug, is_published=True)
    return render(request, "core/page.html", {"page": obj})


# Короткие адреса юридических страниц (на них ссылаются тексты условий и платёжные системы).
# Ведут на страницу на языке посетителя: /ru/p/terms/, /en/p/terms/ …
LEGAL_SHORTCUTS = {"terms-of-service": "terms", "privacy-policy": "privacy", "refund-policy": "refunds"}


def legal_shortcut(request, shortcut):
    from django.urls import reverse
    from django.utils import translation

    lang = translation.get_language_from_request(request)
    with translation.override(lang):
        return redirect(reverse("core:page", args=[LEGAL_SHORTCUTS[shortcut]]))


@cache_page(60 * 60)
def llms_txt(request):
    """/llms.txt — краткое описание сайта для ИИ-ассистентов (формат llmstxt.org), на английском,
    собирается из опубликованных продуктов, их разделов и основных страниц."""
    from django.urls import reverse
    from django.utils import translation

    def url(path):
        return request.build_absolute_uri(path)

    with translation.override("en"):
        lines = [
            "# TechVault",
            "",
            "> TechVault (techvault.tech) is the store of an independent developer of software and games. "
            "Products are sold, updated and supported directly by the developer. "
            "Pages are available in English (/en/), Russian (/ru/) and Ukrainian (/uk/).",
            "",
            "## Products",
        ]
        for p in _published_products():
            facts = [f"version {p.version} ({p.get_release_stage_display()})", p.get_platform_display()]
            if p.price_on_request:
                facts.append("price on request")
            elif p.is_free:
                facts.append("free")
            else:
                facts.append(f"{p.price:g} {p.currency}")
                if p.is_shareware or p.has_demo:
                    facts.append("free trial/demo")
            lines.append(f"- [{p.title}]({url(p.get_absolute_url())}): {p.loc_short_description} "
                         f"({p.get_kind_display()}; {', '.join(str(f) for f in facts)})")
            for t in p.topics.filter(is_published=True):
                summary = f": {t.loc_summary}" if t.loc_summary else ""
                lines.append(f"  - [{t.loc_title}]({url(t.get_absolute_url())}){summary}")
        lines += ["", "## Main pages",
                  f"- [Catalog]({url(reverse('catalog:list'))}): all software and games",
                  f"- [Software]({url(reverse('catalog:software'))})",
                  f"- [Games]({url(reverse('catalog:games'))})",
                  f"- [Pricing]({url(reverse('core:pricing'))}): prices, license terms and payment methods",
                  f"- [News and devlogs]({url(reverse('news:list'))}): releases and development updates",
                  f"- [Support]({url(reverse('core:contact'))}): contact the developer"]
        if PressKitSettings.load().enabled:
            lines.append(f"- [Press kit]({url(reverse('core:press'))}): logos, screenshots and product facts")
        pages = list(Page.objects.filter(is_published=True).order_by("pk"))
        if pages:
            lines += ["", "## Policies and documentation"]
            lines += [f"- [{pg.title}]({url(pg.get_absolute_url())})" for pg in pages]
        lines += ["", "## Optional", f"- [Sitemap]({url('/sitemap.xml')})"]
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain; charset=utf-8")


@cache_page(60 * 60)
def robots_txt(request):
    lines = [
        "User-agent: *",
        "Disallow: /*/manage/",
        "Disallow: /*/admin/",
        "Disallow: /*/accounts/",
        "Disallow: /*/payments/",
        "Disallow: /payments/",
        "Disallow: /*/forum/",
        "",
        f"Sitemap: {request.build_absolute_uri('/sitemap.xml')}",
    ]
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain")
