from django.conf import settings
from django.core.cache import cache
from django.core.signals import setting_changed
from django.core.validators import MaxValueValidator, MinValueValidator
from django.dispatch import receiver
from django.db import models, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


CURRENCY_CHOICES = [
    ("USD", "USD — US dollar"),
    ("EUR", "EUR — Euro"),
    ("UAH", "UAH — Українська гривня"),
    ("GBP", "GBP — Pound sterling"),
    ("PLN", "PLN — Polski złoty"),
]
_CURRENCY_CACHE_KEY = "payments:currency"


class PaymentSettings(models.Model):
    """Валюта цен и включённые способы оплаты. Одна запись, правится в Панели → Заказы → Способы оплаты.
    Пока записи нет — валюта берётся из PAYMENTS_CURRENCY, оплата картой включена."""

    currency = models.CharField(
        _("валюта цен"), max_length=3, choices=CURRENCY_CHOICES,
        help_text=_("В этой валюте показываются цены и создаются новые заказы и счета. Цены продуктов не "
                    "пересчитываются: после смены валюты проверьте их в разделе «Игры и ПО». "
                    "Уже созданные заказы остаются в своей валюте."),
    )

    card_enabled = models.BooleanField(
        _("оплата картой"), default=True,
        help_text=_("Платёжная система (Paddle или Stripe) должна быть настроена."),
    )
    # Какой набор ключей Paddle из Панели работает; пусто — настройки из файла на сервере
    paddle_mode = models.CharField(
        _("режим Paddle"), max_length=7, blank=True, default="", editable=False,
        choices=[("sandbox", _("Песочница")), ("live", _("Боевой режим"))])

    class Meta:
        verbose_name = _("настройки оплаты")
        verbose_name_plural = _("настройки оплаты")

    def __str__(self):
        return self.currency

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)
        cache.delete(_CURRENCY_CACHE_KEY)

    @classmethod
    def load(cls):
        return cls.objects.filter(pk=1).first() or cls(pk=1, currency=settings.PAYMENTS_CURRENCY)


class PaddleKeys(models.Model):
    """Ключи Paddle, введённые в Панели: по записи на песочницу и боевой режим. В базе — только шифртекст
    (см. payments/paddle.py), поэтому читать и менять их нужно через свойства, а не через поля *_enc."""

    mode = models.CharField(_("режим"), max_length=7, unique=True)
    api_key_enc = models.TextField(blank=True, editable=False)
    client_token_enc = models.TextField(blank=True, editable=False)
    webhook_secret_enc = models.TextField(blank=True, editable=False)
    updated_at = models.DateTimeField(_("изменено"), auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name=_("кто изменил"), null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="+")

    class Meta:
        verbose_name = _("ключи Paddle")
        verbose_name_plural = _("ключи Paddle")

    def __str__(self):
        return f"Paddle {self.mode}"

    def _secret(name):
        def read(self):
            from .paddle import decrypt

            return decrypt(getattr(self, name))

        def write(self, value):
            from .paddle import encrypt

            setattr(self, name, encrypt(value))

        return property(read, write)

    api_key = _secret("api_key_enc")
    client_token = _secret("client_token_enc")
    webhook_secret = _secret("webhook_secret_enc")
    del _secret


@receiver(setting_changed)
def _reset_currency_cache(setting, **kwargs):
    if setting == "PAYMENTS_CURRENCY":
        cache.delete(_CURRENCY_CACHE_KEY)


def current_currency():
    """Валюта цен. Кешируется на минуту: у каждого процесса gunicorn свой кеш, если нет Redis."""
    value = cache.get(_CURRENCY_CACHE_KEY)
    if value is None:
        value = PaymentSettings.load().currency
        cache.set(_CURRENCY_CACHE_KEY, value, 60)
    return value


class Order(models.Model):
    """Покупка платного продукта. Доступ к скачиванию даёт заказ со статусом PAID."""

    class Status(models.TextChoices):
        PENDING = "pending", _("Ожидает оплаты")
        REVIEW = "review", _("Ожидает проверки")
        PAID = "paid", _("Оплачен")
        CANCELLED = "cancelled", _("Отменён")
        FAILED = "failed", _("Ошибка оплаты")
        REFUNDED = "refunded", _("Возврат")

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_("покупатель"), on_delete=models.PROTECT, related_name="orders"
    )
    # Заказ — либо один продукт, либо набор продуктов (bundle)
    product = models.ForeignKey(
        "catalog.Product", verbose_name=_("продукт"), on_delete=models.PROTECT, related_name="orders",
        null=True, blank=True,
    )
    bundle = models.ForeignKey("catalog.ProductBundle", verbose_name=_("набор продуктов"), on_delete=models.PROTECT,
                               null=True, blank=True, related_name="orders")
    # Срок лицензии на момент покупки; подписка с автопродлением — recurring и ID подписки у платёжной системы
    term = models.ForeignKey("catalog.LicenseTerm", verbose_name=_("срок лицензии"), on_delete=models.SET_NULL,
                             null=True, blank=True, related_name="orders")
    recurring = models.BooleanField(_("подписка с автопродлением"), default=False)
    subscription_id = models.CharField(_("ID подписки"), max_length=255, blank=True, db_index=True)
    # Автоматическое продление: заказ-продление ссылается на продлеваемую лицензию
    renews = models.ForeignKey("License", verbose_name=_("продление лицензии"), on_delete=models.SET_NULL,
                               null=True, blank=True, related_name="renewal_orders")
    # Издание (Personal, Technician…); название сохраняется на случай, если издание потом удалят
    edition = models.ForeignKey("catalog.ProductEdition", verbose_name=_("издание"), on_delete=models.SET_NULL,
                                null=True, blank=True, related_name="orders")
    edition_name = models.CharField(_("издание"), max_length=60, blank=True)
    # Цена фиксируется в момент заказа и не зависит от последующих изменений каталога
    amount = models.DecimalField(_("сумма"), max_digits=10, decimal_places=2)
    currency = models.CharField(_("валюта"), max_length=3)
    # Цена без скидки и скидка (распродажа или промокод) — для отчётов и счёта
    list_price = models.DecimalField(_("цена без скидки"), max_digits=10, decimal_places=2, null=True, blank=True)
    discount_percent = models.PositiveSmallIntegerField(_("скидка, %"), default=0)
    promo_code = models.ForeignKey("PromoCode", verbose_name=_("промокод"), on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="orders")
    # Откуда пришёл покупатель: UTM-метки ссылки или сайт-источник (core.attribution)
    utm_source = models.CharField(_("источник (utm_source)"), max_length=100, blank=True)
    utm_medium = models.CharField(_("канал (utm_medium)"), max_length=100, blank=True)
    utm_campaign = models.CharField(_("кампания (utm_campaign)"), max_length=100, blank=True)
    status = models.CharField(_("статус"), max_length=10, choices=Status.choices, default=Status.PENDING)
    provider = models.CharField(_("платёжная система"), max_length=20)
    provider_payment_id = models.CharField(_("ID платежа"), max_length=255, blank=True, db_index=True)
    created_at = models.DateTimeField(_("создан"), auto_now_add=True)
    paid_at = models.DateTimeField(_("оплачен"), null=True, blank=True)
    refund_id = models.CharField(_("ID возврата"), max_length=255, blank=True)
    refunded_at = models.DateTimeField(_("возврат оформлен"), null=True, blank=True)
    # Количество единиц у издания «цена за единицу» (amount — уже за все единицы)
    quantity = models.PositiveSmallIntegerField(_("количество"), default=1)
    # Код оборудования DiskForge Personal (64 hex), если покупатель указал его при покупке
    hardware_code = models.CharField(_("код оборудования"), max_length=64, blank=True)
    # Язык сайта при заказе — на нём придёт письмо о покупке
    language = models.CharField(_("язык"), max_length=8, blank=True)
    receipt_sent_at = models.DateTimeField(_("письмо о покупке отправлено"), null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("заказ")
        verbose_name_plural = _("заказы")

    def __str__(self):
        return f"#{self.pk} {self.item_title} — {self.user} ({self.get_status_display()})"

    def save(self, *args, **kwargs):
        if not self.language:
            from django.utils.translation import get_language

            self.language = (get_language() or settings.FALLBACK_LANGUAGE)[:8]
        super().save(*args, **kwargs)

    @property
    def item(self):
        """Что куплено: продукт или набор."""
        return self.bundle if self.bundle_id else self.product

    @property
    def item_name(self):
        """«DiskForge Technician» — продукт и издание (или набор), без количества."""
        if self.bundle_id:
            return self.bundle.loc_title
        return f"{self.product.title} {self.edition_name}".strip()

    @property
    def item_title(self):
        """Название для заказа и писем; при нескольких единицах — «… × 5»."""
        return f"{self.item_name} × {self.quantity}" if self.quantity > 1 else self.item_name

    @property
    def unit_amount(self):
        return (self.amount / self.quantity).quantize(self.amount) if self.quantity > 1 else self.amount

    @property
    def item_version(self):
        return "" if self.bundle_id else self.product.version

    @property
    def item_url(self):
        return self.item.get_absolute_url()

    def get_absolute_url(self):
        return reverse("payments:result", args=[self.pk])

    @property
    def discount_amount(self):
        return (self.list_price - self.amount) if self.list_price else 0

    @property
    def amount_minor(self):
        """Сумма в минимальных единицах валюты (копейки/центы) для платёжных API."""
        return int(self.amount * 100)

    def mark_paid(self, payment_id=""):
        """Идемпотентно отмечает заказ оплаченным (вызывается и из webhook, и со страницы возврата).
        Заказ «Ожидает проверки» и возвращённый заказ платёжная система сама не открывает: первый
        ждёт решения администратора (set_status), второй — отмены возврата (restore_paid)."""
        with transaction.atomic():
            order = Order.objects.select_for_update().get(pk=self.pk)
            if order.status in {self.Status.PAID, self.Status.REVIEW, self.Status.REFUNDED}:
                return False
            order._open(payment_id)
        self.refresh_from_db()
        return True

    def _open(self, payment_id=""):
        """Оплачен: выдаёт лицензии (post_save), а отозванные при снятии оплаты — возвращает."""
        from .licensing import restore

        self.status = self.Status.PAID
        self.paid_at = timezone.now()
        if payment_id:
            self.provider_payment_id = payment_id
        self.save(update_fields=["status", "paid_at", "provider_payment_id"])
        restore(self)

    # Что администратор может поставить вручную. «Не оплачен» — это «Ожидает оплаты»: счёт можно оплатить снова
    MANUAL_STATUSES = (Status.PAID, Status.REVIEW, Status.PENDING)

    @property
    def can_set_status(self):
        """Деньги, возвращённые через платёжную систему, обратно не придут — такой заказ не меняем."""
        return self.status != self.Status.REFUNDED or self.provider == "invoice"

    def set_status(self, status):
        """Ручная смена статуса в Панели: доступ к скачиванию открывается или закрывается вместе с ней.
        Деньги не переводятся. Возвращает False, если менять нечего или нельзя."""
        if status not in self.MANUAL_STATUSES:
            raise ValueError(status)
        with transaction.atomic():
            order = Order.objects.select_for_update().get(pk=self.pk)
            if order.status == status or not order.can_set_status:
                return False
            was_paid = order.status == self.Status.PAID
            order.refund_id, order.refunded_at = "", None
            if status == self.Status.PAID:
                order.save(update_fields=["refund_id", "refunded_at"])
                order._open()
            else:
                order.status, order.paid_at = status, None
                order.save(update_fields=["status", "paid_at", "refund_id", "refunded_at"])
                if was_paid:
                    from .licensing import revoke

                    revoke(order)
        self.refresh_from_db()
        return True

    def mark_refunded(self, refund_id=""):
        """Возврат денег: доступ к скачиванию закрывается. Идемпотентно."""
        with transaction.atomic():
            order = Order.objects.select_for_update().get(pk=self.pk)
            changed = order.status != self.Status.REFUNDED
            if changed:
                was_paid = order.status == self.Status.PAID
                order.status, order.refunded_at = self.Status.REFUNDED, timezone.now()
                order.refund_id = refund_id or order.refund_id
                order.save(update_fields=["status", "refunded_at", "refund_id"])
                if was_paid:
                    # Доступ по этому заказу закрывается (для продления — сам продлённый срок)
                    from .licensing import revoke

                    revoke(order)
        self.refresh_from_db()
        return changed

    def restore_paid(self):
        """Возврат отклонён или чарджбэк отменён — доступ возвращается."""
        changed = Order.objects.filter(pk=self.pk, status=self.Status.REFUNDED).update(status=self.Status.PAID)
        self.refresh_from_db()
        if changed:
            from .licensing import restore

            restore(self)
        return bool(changed)

    def mark(self, status):
        Order.objects.filter(pk=self.pk, status=self.Status.PENDING).update(status=status)
        self.refresh_from_db()


@receiver(models.signals.post_save, sender=Order)
def _grant_licenses(sender, instance, created, raw=False, **kwargs):
    """Оплаченный заказ (оплата, отметка в Панели, продление подписки) выдаёт лицензии. Повторное
    сохранение ничего не меняет; продление срока — только при создании заказа-продления."""
    if raw or instance.status != Order.Status.PAID:
        return
    from . import licensing

    if instance.renews_id:
        if created:
            licensing.extend(instance.renews, instance)
        return
    licensing.grant(instance)
    from . import diskforge

    diskforge.on_order_paid(instance)
    if not instance.receipt_sent_at:
        # Письмо о покупке со ссылкой на скачивание — один раз, после фиксации транзакции
        from django.db import transaction

        from . import receipts

        transaction.on_commit(lambda: receipts.send_purchase_email(instance.pk))


class LicenseQuerySet(models.QuerySet):
    def active(self):
        now = timezone.now()
        return self.filter(revoked=False).filter(models.Q(expires_at__isnull=True) | models.Q(expires_at__gt=now))


KEY_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # без похожих 0/O, 1/I


def new_license_key():
    """Случайный ключ 5×5 символов (≈125 бит), например 7KQ2M-XW9PD-…"""
    import secrets

    raw = "".join(secrets.choice(KEY_ALPHABET) for _i in range(25))
    return "-".join(raw[i:i + 5] for i in range(0, 25, 5))


def normalize_license_key(value):
    raw = "".join(ch for ch in (value or "").upper() if ch.isalnum())
    raw = raw.replace("O", "0").replace("I", "1")  # 0 и 1 в ключах не встречаются — это опечатки
    return "-".join(raw[i:i + 5] for i in range(0, len(raw), 5)) if len(raw) == 25 else ""


class License(models.Model):
    """Право пользоваться продуктом: выдаётся при оплате заказа (набор — по лицензии на каждый продукт).
    Бессрочная — без даты окончания; срочная закрывает скачивание после expires_at;
    подписка с автопродлением продлевается при каждом списании."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name=_("пользователь"), on_delete=models.CASCADE,
                             related_name="licenses")
    product = models.ForeignKey("catalog.Product", verbose_name=_("продукт"), on_delete=models.CASCADE,
                                related_name="licenses")
    order = models.ForeignKey(Order, verbose_name=_("заказ"), on_delete=models.SET_NULL, null=True, blank=True,
                              related_name="licenses")
    edition = models.ForeignKey("catalog.ProductEdition", verbose_name=_("издание"), on_delete=models.SET_NULL,
                                null=True, blank=True, related_name="licenses")
    edition_name = models.CharField(_("издание"), max_length=60, blank=True)
    bundle = models.ForeignKey("catalog.ProductBundle", verbose_name=_("набор продуктов"), on_delete=models.SET_NULL,
                               null=True, blank=True, related_name="licenses")
    term_name = models.CharField(_("срок лицензии"), max_length=80, blank=True)
    starts_at = models.DateTimeField(_("начало"), default=timezone.now)
    expires_at = models.DateTimeField(_("действует до"), null=True, blank=True)
    auto_renew = models.BooleanField(_("автопродление"), default=False)
    provider = models.CharField(_("платёжная система"), max_length=20, blank=True)
    subscription_id = models.CharField(_("ID подписки"), max_length=255, blank=True, db_index=True)
    revoked = models.BooleanField(_("отозвана"), default=False)
    note = models.CharField(_("заметка"), max_length=200, blank=True)
    created_at = models.DateTimeField(_("создана"), auto_now_add=True)
    # Ключ для активации в программе (payments.keys); лимит устройств фиксируется при выдаче
    key = models.CharField(_("ключ"), max_length=29, unique=True, default=new_license_key, editable=False)
    max_devices = models.PositiveSmallIntegerField(_("устройств"), null=True, blank=True,
                                                   help_text=_("Пусто — без ограничения."))

    objects = LicenseQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("лицензия")
        verbose_name_plural = _("лицензии")
        constraints = [models.UniqueConstraint(fields=["order", "product"], name="one_license_per_order_product")]

    def __str__(self):
        return f"{self.product} {self.edition_name} — {self.user}".replace("  ", " ")

    @property
    def is_active(self):
        return not self.revoked and (self.expires_at is None or self.expires_at > timezone.now())

    def save(self, *args, **kwargs):
        if self._state.adding and self.max_devices is None:
            self.max_devices = self.devices_limit_for(self.product, self.edition)
        super().save(*args, **kwargs)

    @staticmethod
    def devices_limit_for(product, edition=None):
        kind = getattr(edition, "subscription_type", None)
        if kind is not None and kind.devices:
            return kind.devices
        return product.license_devices or None

    @property
    def visible_expires_at(self):
        """Дата окончания без льготных дней подписки — её и показываем покупателю."""
        if self.expires_at and self.auto_renew:
            from .licensing import GRACE

            return self.expires_at - GRACE
        return self.expires_at

    @property
    def renewable(self):
        """Срочную лицензию без автопродления можно продлить заранее — за 30 дней до окончания."""
        from .licensing import RENEW_WINDOW

        return (self.expires_at is not None and not self.auto_renew and not self.revoked
                and self.expires_at - timezone.now() < RENEW_WINDOW)


class LicenseActivation(models.Model):
    """Устройство, на котором активирован ключ лицензии."""

    license = models.ForeignKey(License, verbose_name=_("лицензия"), on_delete=models.CASCADE,
                                related_name="activations")
    device_id = models.CharField(_("ID устройства"), max_length=128)
    device_name = models.CharField(_("устройство"), max_length=100, blank=True)
    created_at = models.DateTimeField(_("активировано"), auto_now_add=True)
    last_seen_at = models.DateTimeField(_("последняя проверка"), default=timezone.now)

    class Meta:
        ordering = ["created_at"]
        verbose_name = _("активация")
        verbose_name_plural = _("активации")
        constraints = [models.UniqueConstraint(fields=["license", "device_id"], name="one_activation_per_device")]

    def __str__(self):
        return self.device_name or self.device_id[:12]


class InvoiceSettings(models.Model):
    """Реквизиты продавца и способ оплаты счетов через Payoneer. Одна запись, правится в Панели."""

    enabled = models.BooleanField(_("принимать оплату по счёту"), default=False)
    seller_name = models.CharField(_("продавец"), max_length=200, default="Maksym Rozhdestvenskyi")
    seller_address = models.TextField(_("адрес продавца"), default="Zhitomirskaya str. 164, Odesa, Ukraine, 65085")
    seller_tax_id = models.CharField(_("налоговый номер продавца"), max_length=64, blank=True)
    seller_email = models.EmailField(_("e-mail для вопросов по счетам"), default="office@techvault.tech")
    payoneer_email = models.EmailField(
        _("e-mail аккаунта Payoneer"), blank=True,
        help_text=_("Клиент с аккаунтом Payoneer может перевести деньги на этот адрес."),
    )
    bank_details_usd = models.TextField(
        _("реквизиты для оплаты в USD"), blank=True,
        help_text=_("Payoneer → Receive → Receiving accounts → USD: банк, получатель, routing (ABA), номер счёта, "
                    "SWIFT. Каждая строка печатается отдельно."),
    )
    bank_details_eur = models.TextField(
        _("реквизиты для оплаты в EUR"), blank=True,
        help_text=_("Payoneer → Receive → Receiving accounts → EUR: банк, получатель, IBAN, BIC."),
    )
    bank_details = models.TextField(
        _("реквизиты для других валют"), blank=True,
        help_text=_("Показываются в счетах в других валютах (UAH, GBP, PLN…)."),
    )
    due_days = models.PositiveSmallIntegerField(_("срок оплаты, дней"), default=14)
    footer = models.TextField(_("примечание в счёте"), blank=True)

    class Meta:
        verbose_name = _("настройки счетов")
        verbose_name_plural = _("настройки счетов")

    def __str__(self):
        return str(_("Реквизиты для счетов"))

    @classmethod
    def load(cls):
        obj, _created = cls.objects.get_or_create(pk=1)
        return obj

    @classmethod
    def accepting(cls, currency=None):
        obj = cls.objects.filter(pk=1).first()
        return bool(obj and obj.enabled and obj.can_pay(currency or current_currency()))

    def bank_details_for(self, currency):
        """Реквизиты в валюте счёта: деньги приходят без конвертации."""
        specific = {"USD": self.bank_details_usd, "EUR": self.bank_details_eur}.get(currency, "")
        return (specific or self.bank_details).strip()

    def can_pay(self, currency):
        return bool(self.payoneer_email or self.bank_details_for(currency))


class Invoice(models.Model):
    """Счёт на оплату заказа (Order.provider == "invoice"). Оплата — через Payoneer, отмечается в Панели."""

    order = models.OneToOneField(Order, verbose_name=_("заказ"), on_delete=models.CASCADE, related_name="invoice")
    company_name = models.CharField(_("компания или ФИО плательщика"), max_length=200)
    tax_id = models.CharField(_("налоговый номер / VAT"), max_length=64, blank=True)
    address = models.TextField(_("адрес"))
    country = models.CharField(_("страна"), max_length=100)
    email = models.EmailField(_("e-mail для счёта"))
    comment = models.TextField(_("комментарий"), blank=True)
    language = models.CharField(_("язык"), max_length=8, default="en")
    due_date = models.DateField(_("оплатить до"))
    payoneer_link = models.URLField(
        _("ссылка на оплату Payoneer"), blank=True, max_length=500,
        help_text=_("Ссылка из Payoneer → Request a payment. Клиент получит её в письме и увидит в счёте."),
    )

    class Meta:
        verbose_name = _("счёт")
        verbose_name_plural = _("счета")

    def __str__(self):
        return self.number

    @property
    def number(self):
        return f"TV-{self.order.created_at:%Y}-{self.order.pk:05d}"

    @property
    def is_overdue(self):
        return self.order.status == Order.Status.PENDING and self.due_date < timezone.localdate()

    def get_absolute_url(self):
        return reverse("payments:invoice", args=[self.order.pk])


DISCOUNT_VALIDATORS = [MinValueValidator(1), MaxValueValidator(90)]


class Sale(models.Model):
    """Распродажа: скидка в процентах на выбранные (или все платные) продукты на время.
    Цена на сайте показывается зачёркнутой рядом с новой, можно включить таймер и баннер."""

    title_ru = models.CharField(_("название (RU)"), max_length=120, help_text=_("Например: «Зимняя распродажа»."))
    title_en = models.CharField(_("название (EN)"), max_length=120, blank=True)
    title_uk = models.CharField(_("название (UK)"), max_length=120, blank=True)
    percent = models.PositiveSmallIntegerField(_("скидка, %"), validators=DISCOUNT_VALIDATORS)
    all_products = models.BooleanField(_("на все платные продукты"), default=False)
    products = models.ManyToManyField("catalog.Product", verbose_name=_("продукты"), blank=True, related_name="sale_campaigns")
    starts_at = models.DateTimeField(_("начало"), default=timezone.now)
    ends_at = models.DateTimeField(_("окончание"))
    show_countdown = models.BooleanField(_("показывать таймер до конца"), default=True)
    show_banner = models.BooleanField(_("баннер вверху сайта"), default=True)
    is_active = models.BooleanField(_("включена"), default=True)

    class Meta:
        ordering = ["-starts_at"]
        verbose_name = _("распродажа")
        verbose_name_plural = _("распродажи")

    def __str__(self):
        return f"{self.title_ru} (−{self.percent}%)"

    @property
    def title(self):
        from django.utils.translation import get_language

        lang = (get_language() or "ru")[:2]
        value = getattr(self, f"title_{lang}", "") if lang in ("en", "uk") else ""
        return value.strip() or self.title_ru

    @property
    def is_running(self):
        now = timezone.now()
        return self.is_active and self.starts_at <= now < self.ends_at


class PromoCode(models.Model):
    """Промокод: скидка в процентах при покупке. Срок и число использований — по желанию.
    Использованием считается оплаченный заказ с этим кодом."""

    code = models.CharField(_("код"), max_length=32, unique=True,
                            help_text=_("Латиница и цифры, например WINTER25. Регистр не важен."))
    percent = models.PositiveSmallIntegerField(_("скидка, %"), validators=DISCOUNT_VALIDATORS)
    all_products = models.BooleanField(_("на все платные продукты"), default=True)
    products = models.ManyToManyField("catalog.Product", verbose_name=_("продукты"), blank=True,
                                      related_name="promo_codes")
    starts_at = models.DateTimeField(_("действует с"), null=True, blank=True)
    ends_at = models.DateTimeField(_("действует до"), null=True, blank=True)
    max_uses = models.PositiveIntegerField(_("максимум использований"), default=0, help_text=_("0 — без ограничения."))
    note = models.CharField(_("заметка"), max_length=200, blank=True,
                            help_text=_("Для себя: где опубликован код (блогер, рассылка, форум…)."))
    is_active = models.BooleanField(_("включён"), default=True)
    created_at = models.DateTimeField(_("создан"), auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("промокод")
        verbose_name_plural = _("промокоды")

    def __str__(self):
        return self.code

    def save(self, *args, **kwargs):
        self.code = self.code.strip().upper()
        super().save(*args, **kwargs)

    @property
    def uses(self):
        return self.orders.filter(status=Order.Status.PAID).count()
