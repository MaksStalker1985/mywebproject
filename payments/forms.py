from django import forms
from django.utils.translation import gettext_lazy as _

from .models import Invoice, InvoiceSettings, PaymentSettings


class InvoiceRequestForm(forms.ModelForm):
    """Реквизиты плательщика, которые клиент указывает при запросе счёта."""

    class Meta:
        model = Invoice
        fields = ["company_name", "tax_id", "country", "address", "email", "comment"]
        widgets = {
            "address": forms.Textarea(attrs={"rows": 3}),
            "comment": forms.Textarea(attrs={"rows": 3}),
        }
        help_texts = {
            "company_name": _("Будет указано в счёте как плательщик."),
            "tax_id": _("Если нужен в счёте: ЕДРПОУ, ИНН, VAT ID и т.п."),
            "email": _("Сюда придёт счёт и ссылка на оплату."),
            "comment": _("Например, номер заказа в вашей бухгалтерии."),
        }


class InvoiceSettingsForm(forms.ModelForm):
    class Meta:
        model = InvoiceSettings
        fields = ["enabled", "seller_name", "seller_address", "seller_tax_id", "seller_email",
                  "payoneer_email", "bank_details_usd", "bank_details_eur", "bank_details", "due_days", "footer"]
        widgets = {
            "seller_address": forms.Textarea(attrs={"rows": 2}),
            "bank_details_usd": forms.Textarea(attrs={"rows": 7}),
            "bank_details_eur": forms.Textarea(attrs={"rows": 6}),
            "bank_details": forms.Textarea(attrs={"rows": 4}),
            "footer": forms.Textarea(attrs={"rows": 3}),
        }

    def clean(self):
        data = super().clean()
        if data.get("enabled") and not (
                data.get("payoneer_email")
                or any((data.get(f) or "").strip() for f in ("bank_details_usd", "bank_details_eur", "bank_details"))):
            raise forms.ValidationError(
                _("Чтобы включить счета, укажите e-mail Payoneer или банковские реквизиты Payoneer."))
        return data


class PaymentSettingsForm(forms.ModelForm):
    """Способы оплаты и валюта: оплата картой (PaymentSettings) и по счёту (InvoiceSettings.enabled)."""

    invoice_enabled = forms.BooleanField(
        label=_("Оплата по счёту (инвойс)"), required=False,
        help_text=_("Реквизиты продавца и банковские реквизиты — на странице «Счета и Payoneer»."),
    )

    class Meta:
        model = PaymentSettings
        fields = ["card_enabled", "invoice_enabled", "currency"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.invoice_settings = InvoiceSettings.load()
        self.fields["invoice_enabled"].initial = self.invoice_settings.enabled
        self.fields["card_enabled"].label = _("Оплата банковской картой")

    def clean(self):
        data = super().clean()
        currency = data.get("currency")
        if data.get("invoice_enabled") and currency and not self.invoice_settings.can_pay(currency):
            self.add_error("invoice_enabled", _(
                "Нет реквизитов для оплаты в %(currency)s. Заполните их на странице «Счета и Payoneer».")
                % {"currency": currency})
        return data

    def save(self, commit=True):
        obj = super().save(commit)
        if commit and self.invoice_settings.enabled != self.cleaned_data["invoice_enabled"]:
            self.invoice_settings.enabled = self.cleaned_data["invoice_enabled"]
            self.invoice_settings.save(update_fields=["enabled"])
        return obj


class InvoicePaymentForm(forms.ModelForm):
    """Панель: ссылка Payoneer «Request a payment» для конкретного счёта."""

    class Meta:
        model = Invoice
        fields = ["payoneer_link"]


class PaddleKeysForm(forms.Form):
    """Ключи Paddle одного режима. Сохранённые значения в форму не возвращаются: пустое поле — «не менять»."""

    api_key = forms.CharField(label=_("API-ключ"), required=False, max_length=300)
    client_token = forms.CharField(label="Client-side token", required=False, max_length=300)
    webhook_secret = forms.CharField(
        label=_("Секрет уведомлений"), required=False, max_length=300,
        help_text=_("Необязательно: кнопка «Подключить уведомления» получит его сама."))

    PREFIXES = {
        "sandbox": {"api_key": "pdl_sdbx_apikey_…", "client_token": "test_…", "webhook_secret": "pdl_ntfset_…"},
        "live": {"api_key": "pdl_live_apikey_…", "client_token": "live_…", "webhook_secret": "pdl_ntfset_…"},
    }

    def __init__(self, *args, mode, keys, **kwargs):
        super().__init__(*args, prefix=mode, **kwargs)
        self.mode, self.keys = mode, keys
        for name, field in self.fields.items():
            saved = getattr(keys, name)
            field.widget = forms.PasswordInput(attrs={
                "autocomplete": "new-password", "spellcheck": "false",
                "placeholder": _("сохранён: …%(end)s — оставьте пустым, чтобы не менять") % {"end": saved[-4:]}
                if saved else self.PREFIXES[mode][name]})

    def _clean_key(self, name, sandbox_mark, live_mark):
        value = self.cleaned_data[name]
        if any(ch.isspace() or not ch.isascii() for ch in value):
            raise forms.ValidationError(_("Скопируйте значение целиком, без пробелов и переносов."))
        if self.mode == "sandbox" and live_mark(value):
            raise forms.ValidationError(_("Это боевой ключ — вставьте его в блок «Боевой режим»."))
        if self.mode == "live" and sandbox_mark(value):
            raise forms.ValidationError(_("Это ключ песочницы — вставьте его в блок «Песочница»."))
        return value

    def clean_api_key(self):
        value = self._clean_key("api_key", lambda v: "_sdbx_" in v, lambda v: "_live_" in v)
        if value.startswith(("test_", "live_", "pdl_ntfset_")):
            raise forms.ValidationError(_("Это не API-ключ: он начинается с pdl_."))
        return value

    def clean_client_token(self):
        value = self._clean_key("client_token", lambda v: v.startswith("test_"), lambda v: v.startswith("live_"))
        # Токен виден в браузере покупателя, поэтому секретный ключ сюда попасть не должен
        if value and not value.startswith(("test_", "live_")):
            raise forms.ValidationError(_("Client-side token начинается с test_ или live_."))
        return value

    def clean_webhook_secret(self):
        return self._clean_key("webhook_secret", lambda v: False, lambda v: False)
