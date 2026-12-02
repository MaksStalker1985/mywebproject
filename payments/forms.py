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
    class Meta:
        model = PaymentSettings
        fields = ["currency"]


class InvoicePaymentForm(forms.ModelForm):
    """Панель: ссылка Payoneer «Request a payment» для конкретного счёта."""

    class Meta:
        model = Invoice
        fields = ["payoneer_link"]
