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
        help_text=_("Платёжная система (Paddle или Stripe) должна быть настроена на сервере."),
    )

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
        PAID = "paid", _("Оплачен")
        CANCELLED = "cancelled", _("Отменён")
        FAILED = "failed", _("Ошибка оплаты")
        REFUNDED = "refunded", _("Возврат")

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_("покупатель"), on_delete=models.PROTECT, related_name="orders"
    )
    product = models.ForeignKey(
        "catalog.Product", verbose_name=_("продукт"), on_delete=models.PROTECT, related_name="orders"
    )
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

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("заказ")
        verbose_name_plural = _("заказы")

    def __str__(self):
        return f"#{self.pk} {self.item_title} — {self.user} ({self.get_status_display()})"

    @property
    def item_title(self):
        """«DiskForge Technician» — продукт и издание для заказа, счёта и писем."""
        return f"{self.product.title} {self.edition_name}".strip()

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
        """Идемпотентно отмечает заказ оплаченным (вызывается и из webhook, и со страницы возврата)."""
        with transaction.atomic():
            order = Order.objects.select_for_update().get(pk=self.pk)
            if order.status == self.Status.PAID:
                return False
            order.status = self.Status.PAID
            order.paid_at = timezone.now()
            if payment_id:
                order.provider_payment_id = payment_id
            order.save(update_fields=["status", "paid_at", "provider_payment_id"])
        self.refresh_from_db()
        return True

    def mark_refunded(self, refund_id=""):
        """Возврат денег: доступ к скачиванию закрывается. Идемпотентно."""
        fields = {"status": self.Status.REFUNDED, "refunded_at": timezone.now()}
        if refund_id:
            fields["refund_id"] = refund_id
        changed = Order.objects.filter(pk=self.pk).exclude(status=self.Status.REFUNDED).update(**fields)
        self.refresh_from_db()
        return bool(changed)

    def restore_paid(self):
        """Возврат отклонён или чарджбэк отменён — доступ возвращается."""
        changed = Order.objects.filter(pk=self.pk, status=self.Status.REFUNDED).update(status=self.Status.PAID)
        self.refresh_from_db()
        return bool(changed)

    def mark(self, status):
        Order.objects.filter(pk=self.pk, status=self.Status.PENDING).update(status=status)
        self.refresh_from_db()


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
