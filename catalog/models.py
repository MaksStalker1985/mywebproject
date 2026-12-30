import uuid
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.urls import reverse
from django.utils.translation import gettext_lazy as _


class ProductQuerySet(models.QuerySet):
    def visible_to(self, user):
        """Опубликованные продукты; группам с правом «тестовые сборки» — ещё и они,
        группам с доступом к панели управления — всё."""
        from accounts import roles

        if roles.is_admin(user):
            return self
        if roles.can_see_test_builds(user):
            return self.filter(models.Q(is_published=True) | models.Q(for_testers=True))
        if user.is_authenticated:
            # Тестовую сборку видят и тестировщики, назначенные именно на этот продукт
            assigned = Product.objects.filter(
                models.Q(alpha_testers=user) | models.Q(beta_testers=user)).values("pk")
            return self.filter(models.Q(is_published=True) | models.Q(for_testers=True, pk__in=assigned))
        return self.filter(is_published=True)


def manifest_content(text):
    """Содержимое манифеста обновлений для Панели (версия, ссылки на файлы). Подписанный манифест
    часто хранит данные в поле payload в base64 — его тоже разбираем. Сам манифест не меняется."""
    import base64
    import binascii
    import json

    try:
        data = json.loads(text)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    payload = data.get("payload")
    if isinstance(payload, str):
        try:
            inner = json.loads(base64.b64decode(payload, validate=True).decode("utf-8"))
        except (binascii.Error, ValueError, UnicodeDecodeError):
            inner = None
        if isinstance(inner, dict):
            data = {**inner, **{k: v for k, v in data.items() if k != "payload"}}
    return data


def manifest_links(data):
    """Все ссылки вида …/downloads/<имя>/<файл> из манифеста: список (имя, файл)."""
    import re

    links = []

    def walk(value):
        if isinstance(value, dict):
            for v in value.values():
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)
        elif isinstance(value, str):
            for m in re.finditer(r"/downloads/([-a-zA-Z0-9_]+)/([^/?#\s\"]+)", value):
                if m.group(2) != "updates.json":
                    links.append((m.group(1), m.group(2)))

    walk(data)
    return links


class Product(models.Model):
    """Игра или программа, доступная для скачивания."""

    class Kind(models.TextChoices):
        GAME = "game", _("Игра")
        SOFTWARE = "software", _("Программа")

    class Platform(models.TextChoices):
        WINDOWS = "windows", "Windows"
        LINUX = "linux", "Linux"
        MACOS = "macos", "macOS"
        CROSS = "cross", _("Кроссплатформенная")

    class Distribution(models.TextChoices):
        """Как распространяется платный продукт."""
        STANDARD = "standard", _("Платный: скачивание после покупки")
        SHAREWARE = "shareware", _("Условно-бесплатный: скачать и попробовать бесплатно, затем купить")

    class Stage(models.TextChoices):
        """Стадия выпуска текущей версии."""
        RELEASE = "release", _("Актуальная версия")
        BETA = "beta", _("Бета-тест")
        ALPHA = "alpha", _("Альфа-тест")

    kind = models.CharField(_("тип"), max_length=10, choices=Kind.choices, default=Kind.GAME)
    title = models.CharField(_("название"), max_length=150)
    slug = models.SlugField(_("адрес"), max_length=160, unique=True)
    genre = models.CharField(_("жанр / категория"), max_length=60, blank=True)
    # Тексты продукта: основное поле — русский вариант (и запасной для всех языков), *_en / *_uk —
    # английский и украинский; пустой перевод — показывается основной текст
    short_description = models.CharField(_("кратко (RU)"), max_length=255)
    short_description_en = models.CharField(_("кратко (EN)"), max_length=255, blank=True)
    short_description_uk = models.CharField(_("кратко (UK)"), max_length=255, blank=True)
    description = models.TextField(
        _("описание (RU)"),
        help_text=_("Пустая строка — новый абзац, «## » в начале строки — подзаголовок, «- » — пункт списка."),
    )
    description_en = models.TextField(_("описание (EN)"), blank=True)
    description_uk = models.TextField(_("описание (UK)"), blank=True)
    # Для карточки на главной: метка над названием и главные возможности списком с галочками
    badge = models.CharField(_("метка (RU)"), max_length=40, blank=True,
                             help_text=_("Например: «Профессиональная программа», «Симулятор». Пусто — тип продукта."))
    badge_en = models.CharField(_("метка (EN)"), max_length=40, blank=True)
    badge_uk = models.CharField(_("метка (UK)"), max_length=40, blank=True)
    features = models.TextField(_("главные возможности (RU)"), blank=True,
                                help_text=_("3–5 строк, каждая — отдельный пункт. Показываются в карточке на главной."))
    features_en = models.TextField(_("главные возможности (EN)"), blank=True)
    features_uk = models.TextField(_("главные возможности (UK)"), blank=True)
    # Страница продукта как лендинг: видео, блоки возможностей, сравнение редакций, вопросы и ответы
    video_url = models.URLField(_("видео (YouTube или Vimeo)"), blank=True,
                                help_text=_("Ссылка на обзор или трейлер. Показывается на странице продукта."))
    highlights = models.TextField(
        _("блоки возможностей (RU)"), blank=True,
        help_text=_("Каждая строка — блок: «Заголовок — описание». 3–9 блоков. Пусто — главные возможности."))
    highlights_en = models.TextField(_("блоки возможностей (EN)"), blank=True)
    highlights_uk = models.TextField(_("блоки возможностей (UK)"), blank=True)
    comparison = models.TextField(
        _("сравнение редакций (RU)"), blank=True,
        help_text=_("Таблица: первая строка — заголовки через «|», например «Возможность | Personal | Technician». "
                    "Далее строки «Функция | + | -»: «+» — галочка, «-» — нет, остальное — текст."))
    comparison_en = models.TextField(_("сравнение редакций (EN)"), blank=True)
    comparison_uk = models.TextField(_("сравнение редакций (UK)"), blank=True)
    faq = models.TextField(
        _("вопросы и ответы (RU)"), blank=True,
        help_text=_("Вопрос — первая строка, ответ — следующие строки. Вопросы разделяются пустой строкой."))
    faq_en = models.TextField(_("вопросы и ответы (EN)"), blank=True)
    faq_uk = models.TextField(_("вопросы и ответы (UK)"), blank=True)
    developer = models.CharField(_("разработчик"), max_length=100, blank=True)
    version = models.CharField(_("версия"), max_length=30, default="1.0")
    release_stage = models.CharField(
        _("стадия"), max_length=10, choices=Stage.choices, default=Stage.RELEASE,
        help_text=_("Показывается в каталоге рядом с номером версии."),
    )
    changelog = models.TextField(
        _("что нового в версии (RU)"), blank=True,
        help_text=_("Список изменений текущей версии. Разметка как в описании."),
    )
    changelog_en = models.TextField(_("что нового в версии (EN)"), blank=True)
    changelog_uk = models.TextField(_("что нового в версии (UK)"), blank=True)
    system_requirements = models.TextField(
        _("системные требования (RU)"), blank=True,
        help_text=_("Например: «- ОС: Windows 10 64-bit», «- Память: 8 ГБ». Разметка как в описании."),
    )
    system_requirements_en = models.TextField(_("системные требования (EN)"), blank=True)
    system_requirements_uk = models.TextField(_("системные требования (UK)"), blank=True)

    # Что получает покупатель — блок «Что входит в лицензию» рядом с ценой
    license_term = models.ForeignKey(
        "LicenseTerm", verbose_name=_("срок лицензии"), on_delete=models.SET_NULL, null=True, blank=True,
        related_name="products",
        help_text=_("Пусто — бессрочно, без пункта в «Что входит». Сроки — Панель → Лицензии и подписки."))
    license_devices = models.PositiveSmallIntegerField(
        _("компьютеров на одну лицензию"), null=True, blank=True, help_text=_("Пусто — не показывать."))
    license_updates = models.ForeignKey(
        "LicenseUpdatePolicy", verbose_name=_("обновления"), on_delete=models.SET_NULL, null=True, blank=True,
        related_name="products", help_text=_("Пусто — не показывать."))
    license_note = models.TextField(
        _("ещё в лицензии (RU)"), blank=True,
        help_text=_("Каждая строка — отдельный пункт, например «Поддержка по e-mail»."))
    license_note_en = models.TextField(_("ещё в лицензии (EN)"), blank=True)
    license_note_uk = models.TextField(_("ещё в лицензии (UK)"), blank=True)
    # Способы оплаты этого продукта (Панель → Заказы → Способы оплаты). Карта и счёт показываются,
    # только если они ещё и включены и настроены для всего сайта.
    pay_card = models.BooleanField(_("оплата картой (Paddle)"), default=True)
    pay_invoice = models.BooleanField(_("оплата по счёту (инвойс)"), default=True)
    pay_contact = models.BooleanField(
        _("связь с производителем"), default=False,
        help_text=_("Кнопка «Связаться с производителем» в окне оплаты: покупатель пишет, как ему удобнее заплатить "
                    "(перевод, другая валюта, оплата от компании…)."))
    corporate_orders = models.BooleanField(
        _("корпоративные заказы"), default=True,
        help_text=_("Кнопка «Корпоративный заказ»: компания пишет, сколько нужно лицензий и какое издание, "
                    "и получает предложение от производителя."))
    # Цена по запросу: вместо цены и «Купить» — «Запросить предложение» (оборудование под проект и т. п.)
    price_on_request = models.BooleanField(
        _("цена по запросу"), default=False,
        help_text=_("Цена не показывается и купить на сайте нельзя: кнопка «Запросить предложение» ведёт к "
                    "форме корпоративного заказа."))
    # Есть издания с разной ценой: в карточках и каталоге цена показывается как «от …» (обновляется сама)
    price_from = models.BooleanField(_("цена «от»"), default=False, editable=False)
    platform = models.CharField(_("платформа"), max_length=10, choices=Platform.choices, default=Platform.WINDOWS)
    cover = models.ImageField(_("обложка"), upload_to="covers/", blank=True)
    file = models.FileField(_("файл"), upload_to="downloads/", blank=True)
    price = models.DecimalField(
        _("цена"), max_digits=10, decimal_places=2, default=Decimal("0"),
        validators=[MinValueValidator(Decimal("0"))],
        help_text=_("0 — бесплатно. Валюта задаётся в Панели → Заказы → Валюта."),
    )
    distribution = models.CharField(
        _("распространение"), max_length=10, choices=Distribution.choices, default=Distribution.STANDARD,
        help_text=_("Для платного продукта. Условно-бесплатный (shareware) скачивают все; покупка — это лицензия "
                    "на использование после пробного периода. Ограничение пробного периода делает сама программа."),
    )
    trial_days = models.PositiveSmallIntegerField(
        _("пробный период, дней"), null=True, blank=True,
        help_text=_("Для условно-бесплатного продукта: показывается на странице. Оставьте пустым, если срока нет."),
    )
    demo_note = models.CharField(
        _("ограничения демо-версии"), max_length=200, blank=True,
        help_text=_("Например: «первые 3 уровня» или «сохранение отключено». Показывается рядом с кнопкой «Демо»."),
    )
    download_count = models.PositiveIntegerField(_("скачиваний"), default=0)
    demo_download_count = models.PositiveIntegerField(_("скачиваний демо"), default=0)
    # Манифест онлайн-обновлений (updates.json), который проверяет сама программа. Хранится и отдаётся
    # байт в байт — в нём подпись издателя, любое изменение её ломает.
    update_manifest = models.TextField(_("манифест обновлений"), blank=True)
    update_slug = models.SlugField(
        _("имя в адресе обновлений"), max_length=120, blank=True,
        help_text=_("Если программа проверяет обновления по другому имени, чем адрес продукта на сайте, "
                    "например /downloads/diskforge-commercial/updates.json. Пусто — как у адреса продукта."))
    update_manifest_at = models.DateTimeField(_("манифест загружен"), null=True, blank=True)
    is_featured = models.BooleanField(_("на главной"), default=False)
    is_published = models.BooleanField(_("опубликовано"), default=True)
    for_testers = models.BooleanField(
        _("тестовая сборка"), default=False,
        help_text=_("Неопубликованный продукт будет доступен группам с правом «тестовые сборки»."),
    )
    # Поисковики: заголовок вкладки и описание в выдаче (пусто — из названия и описания продукта)
    seo_title = models.CharField(
        _("заголовок для поисковиков (RU)"), max_length=70, blank=True,
        help_text=_("До 60 символов: что это и для чего, например «DiskForge — клонирование и резервное копирование "
                    "дисков». Пусто — название и краткое описание."))
    seo_title_en = models.CharField(_("заголовок для поисковиков (EN)"), max_length=70, blank=True)
    seo_title_uk = models.CharField(_("заголовок для поисковиков (UK)"), max_length=70, blank=True)
    seo_description = models.CharField(
        _("описание для поисковиков (RU)"), max_length=170, blank=True,
        help_text=_("140–160 символов — текст под ссылкой в выдаче. Пусто — краткое описание и начало описания."))
    seo_description_en = models.CharField(_("описание для поисковиков (EN)"), max_length=170, blank=True)
    seo_description_uk = models.CharField(_("описание для поисковиков (UK)"), max_length=170, blank=True)
    # Альфа- и бета-версии скачивают только назначенные тестировщики (Панель → Продукты → Тестировщики)
    alpha_testers = models.ManyToManyField(
        settings.AUTH_USER_MODEL, verbose_name=_("альфа-тестировщики"), blank=True, related_name="alpha_test_products",
        help_text=_("Скачивают альфа- и бета-версии."))
    beta_testers = models.ManyToManyField(
        settings.AUTH_USER_MODEL, verbose_name=_("бета-тестировщики"), blank=True, related_name="beta_test_products",
        help_text=_("Скачивают бета-версии."))
    created_at = models.DateTimeField(_("добавлено"), auto_now_add=True)
    updated_at = models.DateTimeField(_("обновлено"), auto_now=True)

    objects = ProductQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("продукт")
        verbose_name_plural = _("продукты")

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("catalog:detail", args=[self.slug])

    @property
    def is_free(self):
        return self.price <= 0 and not self.price_on_request

    @property
    def currency(self):
        from payments.models import current_currency  # payments зависит от catalog

        return current_currency()

    def is_available_to(self, user):
        """Может ли пользователь скачать продукт: бесплатный, куплен, или у его группы есть право
        «платные продукты бесплатно»."""
        from accounts.roles import has_free_access

        if self.is_free or self.is_shareware:
            return True
        if not user.is_authenticated:
            return False
        # Назначенный тестировщик скачивает тестируемую версию без покупки
        return has_free_access(user) or self.is_purchased_by(user) or self.is_tester(user)

    def is_owned_by(self, user):
        """Есть ли у пользователя лицензия: бесплатный, куплен или бесплатно по группе.
        Для условно-бесплатного скачать могут все, а купить нужно, пока лицензии нет."""
        from accounts.roles import has_free_access

        if self.is_free:
            return True
        return user.is_authenticated and (has_free_access(user) or self.is_purchased_by(user))

    @property
    def is_shareware(self):
        return not self.is_free and self.distribution == self.Distribution.SHAREWARE

    def is_visible_to(self, user):
        """Страница продукта видна: опубликованный, доступный по роли, или уже купленный
        (купленное остаётся у покупателя, даже если продукт сняли с публикации)."""
        return (
            Product.objects.visible_to(user).filter(pk=self.pk).exists()
            or self.is_purchased_by(user)
        )

    def is_purchased_by(self, user):
        """Есть действующая лицензия (куплен сам продукт или набор с ним; срок не истёк)."""
        return user.is_authenticated and self.licenses.active().filter(user=user).exists()

    def license_for(self, user):
        """Действующая лицензия пользователя (дольше всех действующая) или None."""
        if not user.is_authenticated:
            return None
        licenses = list(self.licenses.active().filter(user=user).select_related("bundle"))
        return max(licenses, key=lambda x: (x.expires_at is None, x.expires_at or 0, x.auto_renew), default=None)

    def last_expired_license(self, user):
        """Истёкшая лицензия, если действующей нет, — для «Продлить»."""
        if not user.is_authenticated:
            return None
        from django.utils import timezone

        return (self.licenses.filter(user=user, revoked=False, expires_at__lte=timezone.now())
                .order_by("-expires_at").first())

    # --- Издания (Personal, Technician…) со своей ценой
    @property
    def active_editions(self):
        if not hasattr(self, "_active_editions"):
            self._active_editions = [] if self.is_free else list(
                self.editions.filter(is_active=True).select_related(
                    "subscription_type__group", "subscription_type__term", "subscription_type__updates"))
        return self._active_editions

    @property
    def default_edition(self):
        editions = [e for e in self.active_editions if e.price is not None]
        return next((e for e in editions if e.is_default), editions[0] if editions else None)

    def edition_by_id(self, value):
        """Издание, которое можно купить сейчас (активное, с ценой), или None."""
        return next((e for e in self.active_editions if str(e.pk) == str(value) and e.price is not None), None)

    def purchased_edition_ids(self, user):
        """Купленные издания. Заказы без издания (до появления изданий) считаются изданием по умолчанию."""
        if not user.is_authenticated:
            return set()
        rows = self.licenses.active().filter(user=user).values_list("edition_id", "bundle_id")
        ids = {edition for edition, bundle in rows if edition or not bundle}
        if None in ids:
            ids.discard(None)
            default = self.default_edition
            if default:
                ids.add(default.pk)
        return ids

    def sync_edition_price(self):
        """Цена продукта = самое дешёвое издание; «от», если цены изданий разные."""
        prices = [e.price for e in self.editions.filter(is_active=True) if e.price is not None]
        if not prices:
            fields = {"price_from": False}
        else:
            fields = {"price": min(prices), "price_from": len(set(prices)) > 1}
        type(self).objects.filter(pk=self.pk).update(**fields)
        for key, value in fields.items():
            setattr(self, key, value)
        self.__dict__.pop("_active_editions", None)

    @property
    def in_testing(self):
        """Текущая версия — альфа или бета: скачивают только назначенные тестировщики."""
        return self.release_stage in (self.Stage.ALPHA, self.Stage.BETA)

    def is_tester(self, user):
        """Назначен ли пользователь тестировщиком текущей стадии. Альфа-тестировщики получают и бету;
        администраторы сайта — всегда. Вне альфы и беты — False."""
        from accounts.roles import is_admin

        if not self.in_testing or not user.is_authenticated:
            return False
        cache = self.__dict__.setdefault("_tester_cache", {})
        if user.pk not in cache:
            ok = is_admin(user) or self.alpha_testers.filter(pk=user.pk).exists()
            if not ok and self.release_stage == self.Stage.BETA:
                ok = self.beta_testers.filter(pk=user.pk).exists()
            cache[user.pk] = ok
        return cache[user.pk]

    def download_blocked_for(self, user):
        """Альфа/бета: скачать могут назначенные тестировщики и те, кто уже купил продукт раньше."""
        return self.in_testing and not (self.is_tester(user) or self.is_purchased_by(user))

    @property
    def is_test_build(self):
        return not self.is_published and self.for_testers

    @property
    def file_size(self):
        try:
            return self.file.size if self.file else None
        except FileNotFoundError:
            return None

    def _builds(self, edition):
        """Сборки издания в порядке Все ОС → Windows → Linux → macOS (кеш на время запроса)."""
        cache_attr = f"_builds_{edition}"
        if not hasattr(self, cache_attr):
            order = {os_: i for i, os_ in enumerate(ProductBuild.OS.values)}
            builds = [b for b in self.builds.all() if b.file and b.edition == edition]
            setattr(self, cache_attr, sorted(builds, key=lambda b: order[b.os]))
        return getattr(self, cache_attr)

    @property
    def os_builds(self):
        """Полная версия под отдельные ОС."""
        return [b for b in self._builds(ProductBuild.Edition.FULL) if b.os != ProductBuild.OS.ANY]

    @property
    def demo_builds(self):
        """Демо-версия: общий файл (ОС «все») и/или файлы под отдельные ОС."""
        return self._builds(ProductBuild.Edition.DEMO)

    @property
    def has_demo(self):
        return bool(self.pk and self.demo_builds)

    # --- Тексты на языке посетителя
    def _localized(self, name):
        from django.utils import translation

        lang = (translation.get_language() or "ru").split("-")[0]
        if lang in ("en", "uk"):
            value = getattr(self, f"{name}_{lang}", "")
            if value and value.strip():
                return value
        return getattr(self, name)

    @property
    def loc_short_description(self):
        return self._localized("short_description")

    @property
    def page_title(self):
        """<title> страницы продукта: свой из Панели или «Название — краткое описание»."""
        own = self._localized("seo_title").strip()
        if own:
            return own
        short = self.loc_short_description.strip().rstrip(".")
        if not short:
            return self.title
        # Краткое описание часто уже начинается с названия: «DiskForge — …»
        if short.lower().startswith(self.title.lower()):
            return short
        return f"{self.title} — {short}"

    @property
    def meta_description(self):
        """Описание для выдачи: своё из Панели или краткое описание + начало описания (до ~160 символов)."""
        own = self._localized("seo_description").strip()
        if own:
            return own
        import re

        text = self.loc_short_description.strip()
        if text and not text.endswith((".", "!", "?")):
            text += "."
        for sentence in re.split(r"(?<=[.!?])\s+", " ".join(self.loc_description.split())):
            if not sentence or len(text) + len(sentence) + 1 > 160:
                break
            text = f"{text} {sentence}".strip()
        return text[:170]

    @property
    def loc_badge(self):
        return self._localized("badge") or self.get_kind_display()

    @property
    def feature_list(self):
        return [line.strip(" -•\t") for line in self._localized("features").splitlines() if line.strip(" -•\t")][:6]

    # --- Распродажа (промокоды учитываются при оплате, см. payments/pricing.py)
    @property
    def sale(self):
        from payments.pricing import active_sale

        return active_sale(self)

    @property
    def sale_price(self):
        from payments.pricing import quote

        return quote(self, code="").price if self.sale else self.price

    # --- Способы оплаты
    def payment_options(self, user=None):
        """Какие способы оплаты показать покупателю: включены у продукта и доступны на сайте."""
        if self.is_free or self.price_on_request:
            return {"card": False, "invoice": False, "contact": False}
        from payments.models import InvoiceSettings
        from payments.providers import card_checkout_available

        return {
            "card": self.pay_card and card_checkout_available(user),
            "invoice": self.pay_invoice and InvoiceSettings.accepting(),
            "contact": self.pay_contact,
        }

    # --- Отзывы
    def can_review(self, user):
        """Платный продукт оценивают купившие; бесплатный и условно-бесплатный — все вошедшие."""
        if not user.is_authenticated:
            return False
        if self.is_free or self.is_shareware:
            return True
        return self.is_purchased_by(user)

    @property
    def rating_summary(self):
        """{"avg": 4.6, "count": 12, "bars": [(5, n, %), …, (1, n, %)]} по опубликованным отзывам
        (кеш на время запроса) или None, если отзывов нет."""
        if not hasattr(self, "_rating_summary"):
            from django.db.models import Count

            counts = dict(self.reviews.filter(is_published=True).values_list("rating").annotate(n=Count("id")))
            total = sum(counts.values())
            self._rating_summary = None
            if total:
                avg = sum(r * n for r, n in counts.items()) / total
                self._rating_summary = {
                    "avg": round(avg, 1), "count": total, "full_stars": range(int(round(avg))),
                    "empty_stars": range(5 - int(round(avg))),
                    "bars": [(r, counts.get(r, 0), round(100 * counts.get(r, 0) / total)) for r in range(5, 0, -1)],
                }
        return self._rating_summary

    @property
    def buy_label(self):
        """Надпись на кнопке покупки: программа с лицензиями, программа без них или игра."""
        if self.kind == self.Kind.GAME:
            return _("Купить")
        return _("Купить лицензию") if self.is_shareware or self.active_editions else _("Купить программу")

    @property
    def trust_points(self):
        """Короткие доводы в пользу покупки под кнопками: [(иконка, текст)]."""
        points = []
        if self.price_on_request:
            points.append(("users", _("Предложение под ваш проект")))
        elif not self.is_free:
            if self.is_shareware:
                points.append(("play", _("Сначала попробуйте бесплатно")))
            elif self.has_demo:
                points.append(("play", _("Бесплатная демо-версия")))
            else:
                points.append(("refresh", _("Возврат 14 дней, если не скачано")))
            term = self.license_term
            if term and term.is_perpetual and not any(e.term and e.term.auto_renew for e in self.active_editions):
                points.append(("check", _("Разовая оплата, без подписки")))
            elif term and term.auto_renew:
                points.append(("refresh", _("Подписку можно отменить в любой момент")))
        downloads = self.download_count + self.demo_download_count
        if downloads >= 10:
            points.append(("download", _("Скачиваний: %(n)s") % {"n": downloads}))
        points.append(("headset", _("Поддержка напрямую от разработчика")))
        return points

    HIGHLIGHT_ICONS = ("shield", "refresh", "zap", "download", "book", "headset", "check", "globe", "users")

    @property
    def highlight_items(self):
        """Блоки «Возможности»: [{title, text, icon}]. Без заполненных блоков — главные возможности."""
        items = []
        lines = [line.strip(" -•\t") for line in self._localized("highlights").splitlines()]
        for line in [line for line in lines if line] or self.feature_list:
            title, sep, text = line.partition(" — ")
            if not sep:
                title, sep, text = line.partition(" - ")
            items.append({"title": title.strip(), "text": text.strip()})
        for i, item in enumerate(items[:9]):
            item["icon"] = self.HIGHLIGHT_ICONS[i % len(self.HIGHLIGHT_ICONS)]
        return items[:9]

    @property
    def comparison_table(self):
        """Сравнение редакций: {"head": [...], "rows": [[{"yes"|"no"|"text": ...}, ...]]} или None."""
        rows = [[c.strip() for c in line.strip().strip("|").split("|")]
                for line in self._localized("comparison").splitlines() if "|" in line]
        if len(rows) < 2:
            return None
        width = len(rows[0])

        def cell(value):
            if value in ("+", "✓", "✔", "да", "yes", "так"):
                return {"kind": "yes"}
            if value in ("-", "—", "–", "нет", "no", "ні", ""):
                return {"kind": "no"}
            return {"kind": "text", "value": value}

        body = [[row[0]] + [cell(v) for v in (row[1:] + [""] * width)[:width - 1]] for row in rows[1:]]
        return {"head": rows[0], "rows": body}

    @property
    def faq_items(self):
        """Вопросы и ответы: [(вопрос, ответ)] — блоки, разделённые пустой строкой."""
        import re

        items = []
        for block in re.split(r"\n\s*\n", self._localized("faq").replace("\r\n", "\n").strip()):
            lines = block.strip().splitlines()
            if lines and lines[0].strip():
                items.append((lines[0].strip(), "\n".join(lines[1:]).strip()))
        return items

    @property
    def video_embed_url(self):
        """Адрес для встраивания видео (YouTube без cookie, Vimeo без трекинга) или пустая строка."""
        import re

        url = self.video_url or ""
        m = re.search(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|embed/|shorts/|live/)|youtu\.be/)([\w-]{11})", url)
        if m:
            return f"https://www.youtube-nocookie.com/embed/{m.group(1)}?rel=0"
        m = re.search(r"vimeo\.com/(?:video/)?(\d+)", url)
        if m:
            return f"https://player.vimeo.com/video/{m.group(1)}?dnt=1"
        return ""

    @property
    def platform_oses(self):
        """ОС для значков в карточке: по загруженным сборкам (полным и демо),
        а если их нет — по полю «платформа»."""
        order = [o for o in ProductBuild.OS.values if o != ProductBuild.OS.ANY]
        found = {b.os for b in self._builds(ProductBuild.Edition.FULL) + self._builds(ProductBuild.Edition.DEMO)}
        oses = [o for o in order if o in found]
        if oses:
            return oses
        return {"windows": ["windows"], "linux": ["linux"], "macos": ["macos"],
                "cross": ["windows", "linux"]}.get(self.platform, [])

    @property
    def loc_description(self):
        return self._localized("description")

    @property
    def loc_changelog(self):
        return self._localized("changelog")

    @property
    def loc_system_requirements(self):
        return self._localized("system_requirements")

    @property
    def license_points(self):
        """Пункты блока «Что входит в лицензию» (пустой список — блок не показывается)."""
        extra = [line.strip(" -•\t") for line in self._localized("license_note").splitlines() if line.strip(" -•\t")]
        kinds = {e.is_timed for e in self.active_editions}
        if True not in kinds:
            return license_points(self.license_term, self.license_devices, self.license_updates, extra)
        # Есть издания на срок: общие «бессрочная» и «все обновления» верны не для каждого, точный срок — у издания
        choice = [_("Лицензия: бессрочная или на срок — на выбор")] if False in kinds else []
        term = self.license_term if not choice and self.license_term and not self.license_term.is_perpetual else None
        return choice + license_points(term, self.license_devices, None, extra)

    @property
    def update_key(self):
        """Имя продукта в адресах /downloads/<имя>/…"""
        return self.update_slug or self.slug

    @property
    def update_manifest_path(self):
        """Адрес манифеста без языкового префикса: программа не принимает перенаправления."""
        return f"/downloads/{self.update_key}/updates.json"

    @classmethod
    def by_update_key(cls, key):
        """Продукт по имени в адресе обновлений: сначала отдельное имя, потом адрес продукта."""
        return cls.objects.filter(update_slug=key).first() or cls.objects.filter(slug=key).first()

    @property
    def update_manifest_version(self):
        """Версия из манифеста для показа в Панели (если её удаётся найти)."""
        data = manifest_content(self.update_manifest)
        for key in ("version", "latest_version", "latestVersion"):
            if isinstance(data.get(key), (str, int, float)):
                return str(data[key])
        for key in ("latest", "release", "update"):
            if isinstance(data.get(key), dict) and isinstance(data[key].get("version"), (str, int, float)):
                return str(data[key]["version"])
        return ""

    def manifest_file_names(self):
        """Имена файлов, на которые ссылается опубликованный манифест обновлений этого продукта
        (/downloads/<имя в адресе обновлений>/<файл>). Программа скачивает их без входа на сайт."""
        from urllib.parse import unquote

        if not (self.is_published and self.update_manifest):
            return set()
        return {unquote(name) for key, name in manifest_links(manifest_content(self.update_manifest))
                if key == self.update_key}

    def release_files(self):
        """Файлы продукта, которые можно скачать по адресу /downloads/<slug>/<имя файла>:
        список (fieldfile, это демо-версия?)."""
        files = [(self.file, False)] if self.file else []
        files += [(b.file, b.edition == ProductBuild.Edition.DEMO) for b in self.builds.all() if b.file]
        return files

    def demo_for(self, os_name):
        return next((b for b in self.demo_builds if b.os == os_name), None)

    @property
    def has_downloads(self):
        return bool(self.file) or bool(self.pk and self.os_builds)

    def build_for(self, os_name):
        return next((b for b in self.os_builds if b.os == os_name), None)


class ProductBuild(models.Model):
    """Отдельный установочный файл: полная версия под конкретную ОС (кроссплатформенные продукты)
    или демо-версия (общая или под ОС)."""

    class OS(models.TextChoices):
        ANY = "any", _("Все ОС")
        WINDOWS = "windows", "Windows"
        LINUX = "linux", "Linux"
        MACOS = "macos", "macOS"

    class Edition(models.TextChoices):
        FULL = "full", _("Полная версия")
        DEMO = "demo", _("Демо-версия")

    product = models.ForeignKey(Product, verbose_name=_("продукт"), on_delete=models.CASCADE, related_name="builds")
    edition = models.CharField(_("издание"), max_length=4, choices=Edition.choices, default=Edition.FULL)
    os = models.CharField(_("ОС"), max_length=10, choices=OS.choices)
    file = models.FileField(_("файл"), upload_to="downloads/")
    updated_at = models.DateTimeField(_("обновлено"), auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["product", "edition", "os"], name="unique_build_per_os")]
        verbose_name = _("сборка для ОС")
        verbose_name_plural = _("сборки для ОС")

    def __str__(self):
        prefix = f"{self.get_edition_display()}, " if self.edition == self.Edition.DEMO else ""
        return f"{self.product} — {prefix}{self.get_os_display()}"

    @property
    def file_size(self):
        try:
            return self.file.size if self.file else None
        except FileNotFoundError:
            return None

    @property
    def filename(self):
        return self.file.name.rsplit("/", 1)[-1] if self.file else ""


def file_in_use(name):
    """Используется ли файл каким-либо продуктом или сборкой (файлы могут совпадать после копирования)."""
    return Product.objects.filter(file=name).exists() or ProductBuild.objects.filter(file=name).exists()


@receiver(post_delete, sender=ProductBuild)
def _delete_build_file(sender, instance, **kwargs):
    if instance.file and not file_in_use(instance.file.name):
        instance.file.storage.delete(instance.file.name)


class Upload(models.Model):
    """Загрузка большого файла по частям (панель управления): файл собирается в
    MEDIA_ROOT/uploads/<id>.part, после сохранения формы продукта переносится в downloads/.
    Части приходят параллельно и в любом порядке; parts — номера уже принятых частей."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="uploads")
    filename = models.CharField(max_length=255)
    size = models.BigIntegerField()
    received = models.BigIntegerField(default=0)
    chunk_size = models.PositiveIntegerField(default=0)
    parts = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("загрузка файла")
        verbose_name_plural = _("загрузки файлов")

    def __str__(self):
        return f"{self.filename} ({self.received}/{self.size})"

    @property
    def is_complete(self):
        return self.received == self.size

    @property
    def part_count(self):
        return -(-self.size // self.chunk_size) if self.chunk_size else 0

    def part_length(self, index):
        """Размер части с номером index (последняя может быть короче)."""
        return min(self.chunk_size, self.size - index * self.chunk_size)

    def bytes_in(self, parts):
        return sum(self.part_length(i) for i in parts)

    @property
    def temp_path(self):
        return Path(settings.MEDIA_ROOT) / "uploads" / f"{self.pk}.part"

    def discard(self):
        self.temp_path.unlink(missing_ok=True)
        self.delete()


def _screenshot_path(instance, filename):
    # Внутри covers/ — эту папку nginx уже отдаёт публично (как обложки)
    return f"covers/screenshots/{instance.product_id}/{uuid.uuid4().hex}.webp"


class ProductEdition(models.Model):
    """Издание продукта со своей ценой и условиями: Personal, Technician, Business…
    Пустая цена — «по запросу»: вместо оплаты кнопка корпоративного заказа."""

    product = models.ForeignKey(Product, verbose_name=_("продукт"), on_delete=models.CASCADE, related_name="editions")
    subscription_type = models.ForeignKey(
        "SubscriptionType", verbose_name=_("тип подписки"), on_delete=models.PROTECT, null=True, blank=True,
        related_name="editions",
        help_text=_("Название, группа, срок и условия берутся из типа (Панель → Лицензии и подписки). "
                    "Поля ниже — только если у этого продукта они должны отличаться."))
    name = models.CharField(_("название"), max_length=60, blank=True,
                            help_text=_("Например, Personal или Technician. Пусто — из типа подписки."))
    name_en = models.CharField(_("название (EN)"), max_length=60, blank=True)
    name_uk = models.CharField(_("название (UK)"), max_length=60, blank=True)
    description = models.CharField(_("для кого (RU)"), max_length=160, blank=True,
                                   help_text=_("Одна фраза, например «Для домашнего компьютера»."))
    description_en = models.CharField(_("для кого (EN)"), max_length=160, blank=True)
    description_uk = models.CharField(_("для кого (UK)"), max_length=160, blank=True)
    features = models.TextField(_("что входит (RU)"), blank=True, help_text=_("Каждый пункт с новой строки."))
    features_en = models.TextField(_("что входит (EN)"), blank=True)
    features_uk = models.TextField(_("что входит (UK)"), blank=True)
    price = models.DecimalField(_("цена"), max_digits=10, decimal_places=2, null=True, blank=True,
                                help_text=_("В валюте продукта. Пусто — «цена по запросу» (только корпоративный заказ)."))
    is_default = models.BooleanField(_("выбрано по умолчанию"), default=False)
    is_active = models.BooleanField(_("продаётся"), default=True)
    order = models.PositiveSmallIntegerField(_("порядок"), default=10)
    # Цена за единицу (рабочее место): покупатель выбирает количество, сумма = цена × количество
    per_unit = models.BooleanField(_("цена за единицу"), default=False,
                                   help_text=_("Покупатель указывает количество (рабочих мест, лицензий) — до "
                                               "100; сумма = цена × количество."))
    # Подписанная офлайн-лицензия DiskForge (diskforge_licensing): выдаёт администратор после проверки оплаты
    diskforge_edition = models.CharField(
        _("лицензия DiskForge"), max_length=16, blank=True,
        choices=[("personal", "Personal"), ("technician", "Technician"), ("corporate", "Corporate")],
        help_text=_("Если выбрано — после оплаты создаётся заказ на подписанную лицензию DiskForge: администратор "
                    "проверяет оплату и выдаёт лицензию, покупатель получает её по e-mail. Personal привязывается "
                    "к коду оборудования, Corporate — один ключ на список компьютеров компании (до 64). Срок действия "
                    "ключа — из срока лицензии: задайте его в типе подписки."))
    diskforge_lifetime = models.BooleanField(_("Lifetime Upgrades"), default=False,
                                             help_text=_("Пожизненные обновления, включая будущие основные версии "
                                                         "(DiskForge 2.2.4+)."))
    diskforge_features = models.CharField(_("функции DiskForge"), max_length=80,
                                          default="backup,restore,copy,export,flash",
                                          help_text=_("Через запятую: backup, restore, copy, export, flash."))

    class Meta:
        ordering = ["order", "id"]
        verbose_name = _("издание")
        verbose_name_plural = _("издания")

    def __str__(self):
        return f"{self.product.title} {self.display_name}"

    _localized = Product._localized

    def _own_or_type(self, name):
        value = self._localized(name)
        if not value.strip() and self.subscription_type_id:
            return self.subscription_type._localized(name)
        return value

    @property
    def is_timed(self):
        """Лицензия с определённым сроком действия (в том числе подписка)."""
        term = self.term
        return bool(term and not term.is_perpetual)

    @property
    def max_quantity(self):
        from payments.pricing import max_quantity

        return max_quantity(self)

    @property
    def display_name(self):
        """Название без перевода — для заказа и счёта."""
        return self.name or (self.subscription_type.name if self.subscription_type_id else "")

    @property
    def loc_name(self):
        return self._own_or_type("name")

    @property
    def loc_description(self):
        return self._own_or_type("description")

    @property
    def feature_list(self):
        return [line.strip(" -•\t") for line in self._own_or_type("features").splitlines() if line.strip(" -•\t")]

    @property
    def group(self):
        return self.subscription_type.group if self.subscription_type_id else None

    @property
    def term(self):
        """Срок лицензии: из типа подписки, иначе — продукта."""
        t = self.subscription_type
        return (t.term if t and t.term_id else None) or self.product.license_term

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.is_default:
            type(self).objects.filter(product_id=self.product_id).exclude(pk=self.pk).update(is_default=False)
        self.product.sync_edition_price()

    def delete(self, *args, **kwargs):
        product = self.product
        result = super().delete(*args, **kwargs)
        product.sync_edition_price()
        return result


class ProductTopic(models.Model):
    """Страница-раздел продукта под конкретный поисковый запрос: «Загрузочная флешка для восстановления»,
    «Клонирование диска на SSD»… Адрес: /catalog/<продукт>/guides/<раздел>/. Ссылается на продукт
    понятным текстом и показывается списком на странице продукта."""

    product = models.ForeignKey(Product, verbose_name=_("продукт"), on_delete=models.CASCADE, related_name="topics")
    slug = models.SlugField(_("адрес"), max_length=80,
                            help_text=_("Латиницей через дефис, например bootable-usb-recovery."))
    title = models.CharField(_("заголовок (RU)"), max_length=120)
    title_en = models.CharField(_("заголовок (EN)"), max_length=120, blank=True)
    title_uk = models.CharField(_("заголовок (UK)"), max_length=120, blank=True)
    summary = models.CharField(
        _("кратко (RU)"), max_length=170, blank=True,
        help_text=_("Одна-две фразы: описание в поисковой выдаче и в списке разделов на странице продукта."))
    summary_en = models.CharField(_("кратко (EN)"), max_length=170, blank=True)
    summary_uk = models.CharField(_("кратко (UK)"), max_length=170, blank=True)
    body = models.TextField(
        _("текст (RU)"), blank=True,
        help_text=_("Пустая строка — новый абзац, «## » — подзаголовок, «- » — пункт списка, "
                    "[текст ссылки](/ru/catalog/…) — ссылка."))
    body_en = models.TextField(_("текст (EN)"), blank=True)
    body_uk = models.TextField(_("текст (UK)"), blank=True)
    link_text = models.CharField(
        _("текст ссылки на продукт (RU)"), max_length=80, blank=True,
        help_text=_("Понятный текст кнопки-ссылки на продукт, например «программа для клонирования и резервного "
                    "копирования дисков». Пусто — название продукта."))
    link_text_en = models.CharField(_("текст ссылки на продукт (EN)"), max_length=80, blank=True)
    link_text_uk = models.CharField(_("текст ссылки на продукт (UK)"), max_length=80, blank=True)
    order = models.PositiveSmallIntegerField(_("порядок"), default=10)
    is_published = models.BooleanField(_("опубликовано"), default=False)
    updated_at = models.DateTimeField(_("обновлено"), auto_now=True)

    class Meta:
        ordering = ["order", "id"]
        unique_together = [("product", "slug")]
        verbose_name = _("раздел продукта")
        verbose_name_plural = _("разделы продукта")

    def __str__(self):
        return f"{self.product.title}: {self.title}"

    def get_absolute_url(self):
        return reverse("catalog:topic", args=[self.product.slug, self.slug])

    _localized = Product._localized

    @property
    def loc_title(self):
        return self._localized("title")

    @property
    def loc_summary(self):
        return self._localized("summary")

    @property
    def loc_body(self):
        return self._localized("body")

    @property
    def loc_link_text(self):
        return self._localized("link_text").strip() or self.product.title


class ProductImage(models.Model):
    """Скриншот игры или программы для галереи на странице продукта."""

    product = models.ForeignKey(Product, verbose_name=_("продукт"), on_delete=models.CASCADE, related_name="images")
    image = models.ImageField(_("изображение"), upload_to=_screenshot_path)
    thumb = models.ImageField(_("миниатюра"), upload_to=_screenshot_path)
    width = models.PositiveIntegerField(default=0, editable=False)
    height = models.PositiveIntegerField(default=0, editable=False)
    caption = models.CharField(_("подпись"), max_length=200, blank=True)
    order = models.PositiveIntegerField(_("порядок"), default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["order", "id"]
        verbose_name = _("скриншот")
        verbose_name_plural = _("скриншоты")

    def __str__(self):
        return f"{self.product} #{self.pk}"


@receiver(post_delete, sender=ProductImage)
def _delete_screenshot_files(sender, instance, **kwargs):
    for f in (instance.image, instance.thumb):
        if f:
            f.storage.delete(f.name)


class Review(models.Model):
    """Отзыв покупателя или игрока: оценка 1–5 и текст. Один отзыв от человека на продукт,
    его можно изменить. Разработчик может ответить и скрыть отзыв в Панели → Отзывы."""

    product = models.ForeignKey(Product, verbose_name=_("продукт"), on_delete=models.CASCADE, related_name="reviews")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name=_("автор"), on_delete=models.CASCADE,
                             related_name="reviews")
    rating = models.PositiveSmallIntegerField(_("оценка"), choices=[(i, str(i)) for i in range(1, 6)])
    text = models.TextField(_("текст"), max_length=2000, blank=True)
    language = models.CharField(_("язык"), max_length=5, default="ru")
    verified = models.BooleanField(_("подтверждённая покупка"), default=False)
    is_published = models.BooleanField(_("показывать"), default=True)
    reply = models.TextField(_("ответ разработчика"), max_length=2000, blank=True)
    replied_at = models.DateTimeField(_("дата ответа"), null=True, blank=True)
    created_at = models.DateTimeField(_("создан"), auto_now_add=True)
    updated_at = models.DateTimeField(_("изменён"), auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["product", "user"], name="one_review_per_user")]
        verbose_name = _("отзыв")
        verbose_name_plural = _("отзывы")

    def __str__(self):
        return f"{self.product} — {self.user} ({self.rating})"

    @property
    def stars(self):
        return range(self.rating)


# --- Справочники лицензий и подписок (Панель → Лицензии и подписки) ---

class _LocalizedMixin:
    _localized = Product._localized

    @property
    def loc_name(self):
        return self._localized("name")

    @property
    def loc_description(self):
        return self._localized("description")


def _add_period(start, period, count):
    """Дата через count дней/месяцев/лет; 31 января + 1 месяц = последний день февраля."""
    import calendar
    import datetime

    if period == "day":
        return start + datetime.timedelta(days=count)
    months = count * (12 if period == "year" else 1)
    month0 = start.month - 1 + months
    year, month = start.year + month0 // 12, month0 % 12 + 1
    return start.replace(year=year, month=month, day=min(start.day, calendar.monthrange(year, month)[1]))


class LicenseTerm(_LocalizedMixin, models.Model):
    """Срок лицензии: «Бессрочная», «На 1 год», «Подписка на месяц»… По окончании срока скачивание
    закрывается; подписка с автопродлением продлевается автоматически, пока покупатель её не отменит."""

    class Period(models.TextChoices):
        NONE = "", _("бессрочно")
        DAY = "day", _("дней")
        MONTH = "month", _("месяцев")
        YEAR = "year", _("лет")

    name = models.CharField(_("название (RU)"), max_length=80, help_text=_("Например, «На 1 год»."))
    name_en = models.CharField(_("название (EN)"), max_length=80, blank=True)
    name_uk = models.CharField(_("название (UK)"), max_length=80, blank=True)
    period = models.CharField(_("срок"), max_length=5, choices=Period.choices, blank=True)
    period_count = models.PositiveSmallIntegerField(_("сколько"), default=1, validators=[MinValueValidator(1)],
                                                    help_text=_("Например, 1 год или 3 месяца."))
    auto_renew = models.BooleanField(
        _("подписка с автопродлением"), default=False,
        help_text=_("Оплата картой списывается автоматически каждый срок, пока покупатель не отменит подписку. "
                    "Без галочки — разовая оплата: по окончании срока лицензию продлевают новой покупкой."))
    order = models.PositiveSmallIntegerField(_("порядок"), default=10)
    is_active = models.BooleanField(_("используется"), default=True)

    class Meta:
        ordering = ["order", "id"]
        verbose_name = _("срок лицензии")
        verbose_name_plural = _("сроки лицензий")

    def __str__(self):
        return self.name

    @property
    def is_perpetual(self):
        return not self.period

    def end_from(self, start):
        return None if self.is_perpetual else _add_period(start, self.period, self.period_count)


class LicenseUpdatePolicy(_LocalizedMixin, models.Model):
    """Условия обновлений: «Все будущие обновления бесплатно», «Обновления в течение года»…"""

    name = models.CharField(_("название (RU)"), max_length=160)
    name_en = models.CharField(_("название (EN)"), max_length=160, blank=True)
    name_uk = models.CharField(_("название (UK)"), max_length=160, blank=True)
    order = models.PositiveSmallIntegerField(_("порядок"), default=10)

    class Meta:
        ordering = ["order", "id"]
        verbose_name = _("условия обновлений")
        verbose_name_plural = _("условия обновлений")

    def __str__(self):
        return self.name


class SubscriptionGroup(_LocalizedMixin, models.Model):
    """Группа типов подписок для покупателей: «Для дома», «Для бизнеса»…"""

    name = models.CharField(_("название (RU)"), max_length=80)
    name_en = models.CharField(_("название (EN)"), max_length=80, blank=True)
    name_uk = models.CharField(_("название (UK)"), max_length=80, blank=True)
    description = models.CharField(_("описание (RU)"), max_length=200, blank=True)
    description_en = models.CharField(_("описание (EN)"), max_length=200, blank=True)
    description_uk = models.CharField(_("описание (UK)"), max_length=200, blank=True)
    order = models.PositiveSmallIntegerField(_("порядок"), default=10)

    class Meta:
        ordering = ["order", "id"]
        verbose_name = _("группа подписок")
        verbose_name_plural = _("группы подписок")

    def __str__(self):
        return self.name


class SubscriptionType(_LocalizedMixin, models.Model):
    """Тип подписки для всех продуктов: Personal, Technician… Название и условия меняются в одном месте,
    а у продукта издание этого типа задаёт только свою цену."""

    name = models.CharField(_("название (RU)"), max_length=60, help_text=_("Например, Personal или Technician."))
    name_en = models.CharField(_("название (EN)"), max_length=60, blank=True)
    name_uk = models.CharField(_("название (UK)"), max_length=60, blank=True)
    description = models.CharField(_("для кого (RU)"), max_length=160, blank=True)
    description_en = models.CharField(_("для кого (EN)"), max_length=160, blank=True)
    description_uk = models.CharField(_("для кого (UK)"), max_length=160, blank=True)
    features = models.TextField(_("что входит (RU)"), blank=True, help_text=_("Каждый пункт с новой строки."))
    features_en = models.TextField(_("что входит (EN)"), blank=True)
    features_uk = models.TextField(_("что входит (UK)"), blank=True)
    group = models.ForeignKey(SubscriptionGroup, verbose_name=_("группа"), on_delete=models.SET_NULL,
                              null=True, blank=True, related_name="types")
    term = models.ForeignKey(LicenseTerm, verbose_name=_("срок лицензии"), on_delete=models.SET_NULL,
                             null=True, blank=True, related_name="subscription_types",
                             help_text=_("Пусто — как в настройках продукта."))
    updates = models.ForeignKey(LicenseUpdatePolicy, verbose_name=_("обновления"), on_delete=models.SET_NULL,
                                null=True, blank=True, related_name="subscription_types")
    devices = models.PositiveSmallIntegerField(_("компьютеров на одну лицензию"), null=True, blank=True)
    order = models.PositiveSmallIntegerField(_("порядок"), default=10)
    is_active = models.BooleanField(_("используется"), default=True)

    class Meta:
        ordering = ["group__order", "order", "id"]
        verbose_name = _("тип подписки")
        verbose_name_plural = _("типы подписок")

    def __str__(self):
        return f"{self.group.name} · {self.name}" if self.group_id else self.name

    @property
    def feature_list(self):
        return [line.strip(" -•\t") for line in self._localized("features").splitlines() if line.strip(" -•\t")]


def license_points(term=None, devices=None, updates=None, extra=()):
    """Пункты «Что входит в лицензию»."""
    from django.utils.translation import gettext as _g

    points = []
    if term:
        points.append(_g("Лицензия: %(term)s") % {"term": term.loc_name.lower()})
        if term.auto_renew:
            points.append(_g("Продлевается автоматически, отменить можно в любой момент"))
    if devices:
        points.append(_g("Компьютеров на одну лицензию: %(n)s") % {"n": devices})
    if updates:
        points.append(updates.loc_name)
    return points + list(extra)


class ProductBundle(models.Model):
    """Группа продуктов, которая продаётся одной лицензией: например, «Набор специалиста» из двух программ."""

    title = models.CharField(_("название (RU)"), max_length=120)
    title_en = models.CharField(_("название (EN)"), max_length=120, blank=True)
    title_uk = models.CharField(_("название (UK)"), max_length=120, blank=True)
    slug = models.SlugField(_("адрес"), max_length=80, unique=True)
    short_description = models.CharField(_("кратко (RU)"), max_length=200, blank=True)
    short_description_en = models.CharField(_("кратко (EN)"), max_length=200, blank=True)
    short_description_uk = models.CharField(_("кратко (UK)"), max_length=200, blank=True)
    description = models.TextField(_("описание (RU)"), blank=True)
    description_en = models.TextField(_("описание (EN)"), blank=True)
    description_uk = models.TextField(_("описание (UK)"), blank=True)
    products = models.ManyToManyField(Product, verbose_name=_("продукты"), related_name="bundles")
    price = models.DecimalField(_("цена"), max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    subscription_type = models.ForeignKey(
        SubscriptionType, verbose_name=_("тип подписки"), on_delete=models.SET_NULL, null=True, blank=True,
        related_name="bundles", help_text=_("Даёт название условий, срок и обновления. Купившему набор "
                                            "засчитывается издание этого типа в каждом продукте."))
    term = models.ForeignKey(LicenseTerm, verbose_name=_("срок лицензии"), on_delete=models.SET_NULL, null=True,
                             blank=True, related_name="bundles", help_text=_("Пусто — срок из типа подписки."))
    is_published = models.BooleanField(_("опубликовано"), default=False)
    order = models.PositiveSmallIntegerField(_("порядок"), default=10)
    created_at = models.DateTimeField(_("создано"), auto_now_add=True)

    class Meta:
        ordering = ["order", "id"]
        verbose_name = _("набор продуктов")
        verbose_name_plural = _("наборы продуктов")

    def __str__(self):
        return self.title

    _localized = Product._localized
    currency = Product.currency
    is_free = False

    def get_absolute_url(self):
        return reverse("catalog:bundle", args=[self.slug])

    @property
    def loc_title(self):
        return self._localized("title")

    @property
    def loc_short_description(self):
        return self._localized("short_description")

    @property
    def loc_description(self):
        return self._localized("description")

    @property
    def license_term_obj(self):
        return self.term or (self.subscription_type.term if self.subscription_type_id else None)

    @property
    def license_points(self):
        t = self.subscription_type
        return license_points(self.license_term_obj, t.devices if t else None, t.updates if t else None,
                              t.feature_list if t else ())

    @property
    def separate_total(self):
        """Сколько стоили бы продукты по отдельности — для «выгода …». У продукта с изданиями берётся цена
        издания того же типа подписки, что и у набора, иначе издания по умолчанию."""
        total = Decimal(0)
        for p in self.products.all():
            if p.is_free:
                continue
            editions = p.active_editions
            same = next((e for e in editions if self.subscription_type_id
                         and e.subscription_type_id == self.subscription_type_id), None)
            edition = same or p.default_edition
            total += edition.price if edition is not None and edition.price is not None else p.price
        return total

    def payment_options(self, user=None):
        from payments.models import InvoiceSettings
        from payments.providers import card_checkout_available

        return {"card": card_checkout_available(user), "invoice": InvoiceSettings.accepting(), "contact": True}
