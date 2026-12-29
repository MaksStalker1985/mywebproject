from django.db import models
from django.utils.text import format_lazy
from django.utils.translation import gettext_lazy as _


class ContactMessage(models.Model):
    """Обращение к производителю, отправленное через форму связи."""

    class Topic(models.TextChoices):
        GENERAL = "general", _("Общий вопрос")
        SUPPORT = "support", _("Техническая поддержка")
        BUG = "bug", _("Сообщение об ошибке")
        BUSINESS = "business", _("Сотрудничество")
        PAYMENT = "payment", _("Оплата и покупка")
        PRESS = "press", _("Пресса и блогеры")
        TESTING = "testing", _("Участие в тестировании")
        CORPORATE = "corporate", _("Корпоративный заказ")

    name = models.CharField(_("имя"), max_length=100)
    email = models.EmailField(_("e-mail"))
    topic = models.CharField(_("тема"), max_length=20, choices=Topic.choices, default=Topic.GENERAL)
    product = models.ForeignKey(
        "catalog.Product",
        verbose_name=_("продукт"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    message = models.TextField(_("сообщение"))
    created_at = models.DateTimeField(_("создано"), auto_now_add=True)
    is_processed = models.BooleanField(_("обработано"), default=False)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("обращение")
        verbose_name_plural = _("обращения")

    def __str__(self):
        return f"{self.name} <{self.email}>: {self.get_topic_display()}"


class Page(models.Model):
    """Информационная страница (условия, конфиденциальность, возвраты…) с текстом на трёх языках.

    Разметка текста: пустая строка — новый абзац, «## » в начале строки — подзаголовок,
    «- » — пункт списка. HTML не допускается.
    """

    slug = models.SlugField(_("адрес"), unique=True)
    title_ru = models.CharField(_("заголовок (RU)"), max_length=150)
    title_en = models.CharField(_("заголовок (EN)"), max_length=150, blank=True)
    title_uk = models.CharField(_("заголовок (UK)"), max_length=150, blank=True)
    body_ru = models.TextField(_("текст (RU)"))
    body_en = models.TextField(_("текст (EN)"), blank=True)
    body_uk = models.TextField(_("текст (UK)"), blank=True)
    show_in_footer = models.BooleanField(_("ссылка в подвале"), default=True)
    is_published = models.BooleanField(_("опубликовано"), default=True)
    order = models.PositiveSmallIntegerField(_("порядок"), default=0)
    updated_at = models.DateTimeField(_("обновлено"), auto_now=True)

    class Meta:
        ordering = ["order", "slug"]
        verbose_name = _("страница")
        verbose_name_plural = _("страницы")

    def __str__(self):
        return self.title_ru

    def get_absolute_url(self):
        from django.urls import reverse

        return reverse("core:page", args=[self.slug])

    def _localized(self, field):
        from django.utils.translation import get_language

        lang = (get_language() or "ru")[:2]
        return getattr(self, f"{field}_{lang}", "") or getattr(self, f"{field}_ru")

    @property
    def title(self):
        return self._localized("title")

    @property
    def body(self):
        return self._localized("body")


LANGS = ("ru", "en", "uk")


def _i18n_fields(name, label, max_length=None, **kwargs):
    """Три поля одного текста: name_ru, name_en, name_uk."""
    fields = {}
    for lang in LANGS:
        verbose = format_lazy("{} ({})", label, lang.upper())
        if max_length:
            fields[f"{name}_{lang}"] = models.CharField(verbose, max_length=max_length, blank=True, **kwargs)
        else:
            fields[f"{name}_{lang}"] = models.TextField(verbose, blank=True, **kwargs)
    return fields


class HomeSettings(models.Model):
    """Содержимое главной страницы, редактируется в Панели → Главная страница. Одна запись.

    Пустое поле — показывается стандартный текст сайта (переведённый на язык посетителя).
    Заполнен только русский вариант — он показывается на всех языках.
    """

    locals().update(_i18n_fields("announcement", _("объявление"), max_length=300))
    announcement_url = models.CharField(_("ссылка объявления"), max_length=300, blank=True)
    locals().update(_i18n_fields("eyebrow", _("надзаголовок"), max_length=80))
    locals().update(_i18n_fields("title", _("заголовок"), max_length=160))
    locals().update(_i18n_fields("lead", _("описание")))
    locals().update(_i18n_fields("button1", _("кнопка 1"), max_length=40))
    button1_url = models.CharField(_("ссылка кнопки 1"), max_length=300, blank=True)
    locals().update(_i18n_fields("button2", _("кнопка 2"), max_length=40))
    button2_url = models.CharField(_("ссылка кнопки 2"), max_length=300, blank=True)
    hero_image = models.ImageField(
        _("картинка справа"), upload_to="covers/home/", blank=True,
        help_text=_("Большая картинка главного блока — например, окно программы и кадр из игры. "
                    "Лучше 1600×900 и больше, PNG, JPG или WebP, до 5 МБ. Пусто — эмблема TechVault."),
    )
    show_stats = models.BooleanField(_("показывать преимущества под главным блоком"), default=True)
    show_featured = models.BooleanField(_("показывать блок продуктов"), default=True)
    locals().update(_i18n_fields("featured_title", _("заголовок блока продуктов"), max_length=80))
    show_latest = models.BooleanField(_("показывать новости и подписку"), default=True)
    show_forum = models.BooleanField(_("показывать быстрые ссылки (документация, форум, поддержка)"), default=True)

    # --- Праздничное оформление (Панель → Праздничное оформление)
    class Festive(models.TextChoices):
        OFF = "off", _("Выключено")
        AUTO = "auto", _("Автоматически по календарю")
        CHRISTMAS = "christmas", _("Рождество и Новый год: снег и гирлянда")
        EASTER = "easter", _("Пасха: яйца и цветы")
        VALENTINE = "valentine", _("День святого Валентина: сердца")
        HALLOWEEN = "halloween", _("Хэллоуин: тыквы и летучие мыши")
        AUTUMN = "autumn", _("Осень: листопад")
        CONFETTI = "confetti", _("Праздник или акция: конфетти")

    class FestiveScope(models.TextChoices):
        ALL = "all", _("На всех страницах")
        HOME = "home", _("Только на главной")

    class FestiveIntensity(models.TextChoices):
        LOW = "low", _("Слабо")
        NORMAL = "normal", _("Обычно")
        HIGH = "high", _("Сильно")

    festive_effect = models.CharField(_("эффект"), max_length=12, choices=Festive.choices, default=Festive.OFF)
    festive_start = models.DateField(_("показывать с"), null=True, blank=True)
    festive_end = models.DateField(_("показывать по"), null=True, blank=True)
    festive_scope = models.CharField(_("где показывать"), max_length=5, choices=FestiveScope.choices,
                                     default=FestiveScope.ALL)
    festive_intensity = models.CharField(_("сила эффекта"), max_length=6, choices=FestiveIntensity.choices,
                                         default=FestiveIntensity.NORMAL)
    updated_at = models.DateTimeField(_("обновлено"), auto_now=True)

    class Meta:
        verbose_name = _("главная страница")
        verbose_name_plural = _("главная страница")

    def __str__(self):
        return str(_("Главная страница"))

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        return cls.objects.filter(pk=1).first() or cls(pk=1)

    def get_absolute_url(self):
        from django.urls import reverse

        return reverse("core:home")

    def text(self, name, default=""):
        """Текст на языке посетителя → русский вариант → стандартный текст сайта."""
        from django.utils.translation import get_language

        lang = (get_language() or "ru")[:2]
        return (getattr(self, f"{name}_{lang}", "") or getattr(self, f"{name}_ru", "")).strip() or str(default)


class CatalogTexts(models.Model):
    """Тексты разделов каталога (Панель → Тексты каталога): «Все продукты», «Программы», «Игры».
    Показываются под списком продуктов. Пусто — стандартный короткий текст."""

    all = models.TextField(_("все продукты (RU)"), blank=True)
    all_en = models.TextField(_("все продукты (EN)"), blank=True)
    all_uk = models.TextField(_("все продукты (UK)"), blank=True)
    software = models.TextField(_("программы (RU)"), blank=True)
    software_en = models.TextField(_("программы (EN)"), blank=True)
    software_uk = models.TextField(_("программы (UK)"), blank=True)
    games = models.TextField(_("игры (RU)"), blank=True)
    games_en = models.TextField(_("игры (EN)"), blank=True)
    games_uk = models.TextField(_("игры (UK)"), blank=True)

    class Meta:
        verbose_name = _("тексты каталога")
        verbose_name_plural = _("тексты каталога")

    def __str__(self):
        return str(_("Тексты каталога"))

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        return cls.objects.filter(pk=1).first() or cls(pk=1)

    def text(self, name):
        from django.utils import translation

        lang = (translation.get_language() or "ru").split("-")[0]
        if lang in ("en", "uk"):
            value = getattr(self, f"{name}_{lang}", "")
            if value and value.strip():
                return value
        return getattr(self, name)


class PressKitSettings(models.Model):
    """Пресс-кит для журналистов и блогеров (Панель → Для прессы). Одна запись."""

    enabled = models.BooleanField(
        _("показывать страницу «Для прессы»"), default=True,
        help_text=_("Ссылка появляется в подвале сайта."))
    about = models.TextField(
        _("о разработчике (RU)"), blank=True,
        help_text=_("Пусто — стандартный текст. Пустая строка — новый абзац."))
    about_en = models.TextField(_("о разработчике (EN)"), blank=True)
    about_uk = models.TextField(_("о разработчике (UK)"), blank=True)
    press_email = models.EmailField(
        _("e-mail для прессы"), blank=True, help_text=_("Пусто — адрес поддержки сайта."))
    review_keys = models.BooleanField(
        _("выдаём ключи для обзоров"), default=True,
        help_text=_("Показывать кнопку «Запросить ключ для обзора» — она открывает форму обращения "
                    "с темой «Пресса и блогеры»."))
    terms = models.TextField(
        _("условия использования материалов (RU)"), blank=True,
        help_text=_("Пусто — стандартный текст: материалы можно свободно использовать в обзорах и новостях."))
    terms_en = models.TextField(_("условия использования материалов (EN)"), blank=True)
    terms_uk = models.TextField(_("условия использования материалов (UK)"), blank=True)

    class Meta:
        verbose_name = _("пресс-кит")
        verbose_name_plural = _("пресс-кит")

    def __str__(self):
        return str(_("Для прессы"))

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        return cls.objects.filter(pk=1).first() or cls(pk=1)

    def _localized(self, name):
        from django.utils import translation

        lang = (translation.get_language() or "ru").split("-")[0]
        if lang in ("en", "uk"):
            value = getattr(self, f"{name}_{lang}", "")
            if value and value.strip():
                return value
        return getattr(self, name)

    @property
    def loc_about(self):
        return self._localized("about").strip() or _(
            "TechVault — независимый разработчик программ и симуляторов. Мы сами пишем, тестируем и продаём "
            "свои продукты — напрямую, без издателей и посредников.")

    @property
    def loc_terms(self):
        return self._localized("terms").strip() or _(
            "Логотипы, обложки и снимки экрана можно свободно использовать в обзорах, новостях, видео и стримах. "
            "Пожалуйста, не изменяйте логотипы и указывайте ссылку на techvault.tech.")


class MarketingSettings(models.Model):
    """Продвижение (Панель → Продвижение): аналитика без cookie и подтверждение сайта в поисковиках."""

    class Analytics(models.TextChoices):
        OFF = "off", _("Выключена")
        PLAUSIBLE = "plausible", "Plausible"
        UMAMI = "umami", "Umami"

    analytics = models.CharField(_("аналитика"), max_length=10, choices=Analytics.choices, default=Analytics.OFF)
    analytics_domain = models.CharField(
        _("домен сайта в аналитике"), max_length=100, blank=True,
        help_text=_("Plausible: домен, как он добавлен в Plausible, например techvault.tech."))
    analytics_site_id = models.CharField(
        _("ID сайта"), max_length=64, blank=True,
        help_text=_("Umami: Website ID из настроек сайта в Umami."))
    analytics_script = models.URLField(
        _("адрес скрипта"), blank=True,
        help_text=_("Пусто — облачный сервис (plausible.io или cloud.umami.is). Для своего сервера — его адрес "
                    "скрипта, например https://stats.techvault.tech/script.js."))
    google_verification = models.CharField(
        _("Google Search Console"), max_length=100, blank=True,
        help_text=_("Код из метатега google-site-verification (только значение content)."))
    bing_verification = models.CharField(
        _("Bing Webmaster Tools"), max_length=100, blank=True,
        help_text=_("Код из метатега msvalidate.01 (только значение content)."))

    class Meta:
        verbose_name = _("настройки продвижения")
        verbose_name_plural = _("настройки продвижения")

    def __str__(self):
        return str(_("Продвижение"))

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        return cls.objects.filter(pk=1).first() or cls(pk=1)

    @property
    def script_url(self):
        if self.analytics_script:
            return self.analytics_script
        return {"plausible": "https://plausible.io/js/script.js",
                "umami": "https://cloud.umami.is/script.js"}.get(self.analytics, "")

    @property
    def is_ready(self):
        return (self.analytics == "plausible" and bool(self.analytics_domain)) or \
               (self.analytics == "umami" and bool(self.analytics_site_id))


class SiteContent(models.Model):
    """Свои тексты и картинки вместо встроенных в шаблоны (core/site_content.py). Одна запись."""

    texts = models.JSONField(default=dict, blank=True)   # ключ → {"ru": …, "en": …, "uk": …}
    images = models.JSONField(default=dict, blank=True)  # ключ → имя файла в media
    updated_at = models.DateTimeField(_("обновлено"), auto_now=True)

    class Meta:
        verbose_name = _("тексты и картинки сайта")
        verbose_name_plural = _("тексты и картинки сайта")

    def __str__(self):
        return str(_("Тексты и картинки сайта"))

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        return cls.objects.filter(pk=1).first() or cls(pk=1)

    def get_absolute_url(self):
        from django.urls import reverse

        return reverse("core:home")
