"""Тексты и картинки, встроенные в шаблоны (шапка, главная, подвал). Администратор может заменить их
в Панели → «Тексты и картинки сайта»; пустое значение — стандартный текст или картинка.

Чтобы сделать редактируемым ещё один текст: строка в TEXTS и тег {% site_text "ключ" %} в шаблоне."""
from django.db import DatabaseError
from django.templatetags.static import static
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _

# Раздел → {ключ: стандартный текст}
TEXTS = {
    _("Шапка и меню"): {
        "tagline1": _("Программы и симуляторы"),
        "tagline2": _("от независимого разработчика"),
        "menu_home": _("Главная"),
        "menu_products": _("Продукты"),
        "menu_pricing": _("Цены"),
        "menu_docs": _("Документация"),
        "menu_community": _("Сообщество"),
        "menu_support": _("Поддержка"),
    },
    _("Главная: преимущества"): {
        "perk1_title": _("Напрямую от разработчика"),
        "perk1_text": _("Без посредников и перекупщиков"),
        "perk2_title": _("Безопасная покупка"),
        "perk2_text": _("Защищённые платежи"),
        "perk3_title": _("Регулярные обновления"),
        "perk3_text": _("Постоянные улучшения"),
        "perk4_title": _("Личная поддержка"),
        "perk4_text": _("Помощь напрямую от автора"),
    },
    _("Главная: быстрые ссылки"): {
        "link_docs_title": _("Документация"),
        "link_docs_text": _("Руководства и инструкции"),
        "link_news_title": _("Что нового"),
        "link_news_text": _("История версий"),
        "link_roadmap_title": _("План развития"),
        "link_roadmap_text": _("Что готовится"),
        "link_forum_title": _("Форум сообщества"),
        "link_forum_text": _("Обсуждения и предложения"),
        "link_support_title": _("Поддержка"),
        "link_support_text": _("Техническая помощь"),
    },
    _("Главная: новости и подписка"): {
        "news_title": _("Последние новости"),
        "subscribe_title": _("Будьте в курсе"),
        "subscribe_text": _("Обновления программ, новости разработки и специальные предложения."),
        "subscribe_button": _("Подписаться"),
        "subscribe_note": _("Без спама. Отписаться можно в любой момент по ссылке в письме."),
    },
    _("Подвал и поисковики"): {
        "footer_about": _("Программы и симуляторы от независимого разработчика — напрямую, без посредников."),
        "footer_bottom": _("Игры и программы от производителя."),
        "description": _("TechVault — официальный магазин игр и программ: покупка, скачивание и обновления "
                         "напрямую от производителя."),
    },
}
DEFAULTS = {key: text for group in TEXTS.values() for key, text in group.items()}

# Ключ → (подпись, стандартная картинка в static)
IMAGES = {
    "logo_dark": (_("Логотип в шапке: тёмная тема"), "img/logo-header-dark.webp"),
    "logo_light": (_("Логотип в шапке: светлая тема"), "img/logo-header-light.webp"),
    "emblem_dark": (_("Эмблема на главной: тёмная тема"), "img/emblem-dark.webp"),
    "emblem_light": (_("Эмблема на главной: светлая тема"), "img/emblem-light.webp"),
    "og_image": (_("Картинка для соцсетей (1200×630)"), "img/og-image.png"),
    "favicon": (_("Значок вкладки браузера (64×64)"), "img/favicon.png"),
}


def load(request=None):
    """Настройки сайта, один запрос к базе на страницу."""
    from .models import SiteContent

    content = getattr(request, "_site_content", None)
    if content is None:
        try:
            content = SiteContent.load()
        except DatabaseError:  # страница ошибки должна открыться и без базы
            content = SiteContent(pk=1)
        if request is not None:
            request._site_content = content
    return content


def text(key, default=None, request=None):
    """Свой текст на языке посетителя → русский вариант → стандартный (переведённый)."""
    values = load(request).texts.get(key) or {}
    lang = (get_language() or "ru")[:2]
    return values.get(lang) or values.get("ru") or str(DEFAULTS[key] if default is None else default)


def image_url(key, request=None):
    from django.core.files.storage import default_storage

    name = load(request).images.get(key)
    return default_storage.url(name) if name else static(IMAGES[key][1])
