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
