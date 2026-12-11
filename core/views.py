import logging

from django.conf import settings
from django.contrib import messages
from django.core.mail import EmailMessage
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import cache_page
from django.utils.translation import gettext as _

from catalog.models import Product

from .forms import ContactForm
from .models import ContactMessage, HomeSettings, Page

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
                to=[settings.CONTACT_EMAIL],
                reply_to=[msg.email],
            ).send()
        except Exception:
            log.exception("Не удалось отправить письмо из формы связи на %s", settings.CONTACT_EMAIL)
        messages.success(request, _("Спасибо! Ваше сообщение отправлено, мы ответим в ближайшее время."))
        return redirect("core:contact")
    return render(request, "core/contact.html", {"form": form, "contact_email": settings.CONTACT_EMAIL})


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
