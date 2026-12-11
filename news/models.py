import secrets

from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _


def _lang():
    lang = (get_language() or "ru")[:2]
    return lang if lang in ("en", "uk") else "ru"


class NewsQuerySet(models.QuerySet):
    def published(self):
        return self.filter(is_published=True, published_at__lte=timezone.now())


class News(models.Model):
    """Новость или запись разработчика: выпуск обновления, дневник разработки, объявление.
    Тексты на трёх языках; пустой перевод — показывается русский."""

    class Tag(models.TextChoices):
        UPDATE = "update", _("Обновление")
        DEVLOG = "devlog", _("Дневник разработки")
        NEWS = "news", _("Новость")

    slug = models.SlugField(_("адрес"), max_length=160, unique=True)
    tag = models.CharField(_("тип"), max_length=10, choices=Tag.choices, default=Tag.NEWS)
    product = models.ForeignKey("catalog.Product", verbose_name=_("продукт"), on_delete=models.SET_NULL,
                                null=True, blank=True, related_name="news")
    title_ru = models.CharField(_("заголовок (RU)"), max_length=200)
    title_en = models.CharField(_("заголовок (EN)"), max_length=200, blank=True)
    title_uk = models.CharField(_("заголовок (UK)"), max_length=200, blank=True)
    excerpt_ru = models.CharField(_("кратко (RU)"), max_length=300, blank=True,
                                  help_text=_("Одна-две фразы для карточки на главной и в списке новостей."))
    excerpt_en = models.CharField(_("кратко (EN)"), max_length=300, blank=True)
    excerpt_uk = models.CharField(_("кратко (UK)"), max_length=300, blank=True)
    body_ru = models.TextField(_("текст (RU)"), blank=True,
                               help_text=_("Пустая строка — новый абзац, «## » — подзаголовок, «- » — пункт списка."))
    body_en = models.TextField(_("текст (EN)"), blank=True)
    body_uk = models.TextField(_("текст (UK)"), blank=True)
    image = models.ImageField(_("картинка"), upload_to="covers/news/", blank=True)
    published_at = models.DateTimeField(_("дата публикации"), default=timezone.now)
    is_published = models.BooleanField(_("опубликовано"), default=True)

    objects = NewsQuerySet.as_manager()

    class Meta:
        ordering = ["-published_at"]
        verbose_name = _("новость")
        verbose_name_plural = _("новости")

    def __str__(self):
        return self.title_ru

    def _tr(self, name):
        lang = _lang()
        if lang != "ru":
            value = getattr(self, f"{name}_{lang}")
            if value and value.strip():
                return value
        return getattr(self, f"{name}_ru")

    @property
    def title(self):
        return self._tr("title")

    @property
    def excerpt(self):
        return self._tr("excerpt")

    @property
    def body(self):
        return self._tr("body")

    def get_absolute_url(self):
        return reverse("news:detail", args=[self.slug])


class Subscriber(models.Model):
    """Подписчик рассылки. Подписка подтверждается по ссылке из письма (double opt-in);
    в каждом письме — ссылка для отписки."""

    email = models.EmailField(_("e-mail"), unique=True)
    language = models.CharField(_("язык"), max_length=5, default="ru")
    token = models.CharField(max_length=64, unique=True, editable=False)
    confirmed = models.BooleanField(_("подтверждён"), default=False)
    created_at = models.DateTimeField(_("подписался"), auto_now_add=True)
    confirmed_at = models.DateTimeField(_("подтвердил"), null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("подписчик")
        verbose_name_plural = _("подписчики")

    def __str__(self):
        return self.email

    def save(self, *args, **kwargs):
        if not self.token:
            self.token = secrets.token_urlsafe(32)
        super().save(*args, **kwargs)
