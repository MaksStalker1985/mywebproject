from django.contrib import admin

from .models import Invoice, InvoiceSettings, Order


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ["id", "product", "user", "amount", "currency", "status", "provider", "created_at", "paid_at"]
    list_filter = ["status", "provider", "product"]
    search_fields = ["user__username", "user__email", "provider_payment_id"]
    readonly_fields = ["user", "product", "amount", "currency", "provider", "provider_payment_id", "created_at", "paid_at"]
    date_hierarchy = "created_at"


@admin.register(Invoice)
class InvoiceAdmin(admin.ModelAdmin):
    list_display = ["__str__", "company_name", "email", "due_date", "order"]
    search_fields = ["company_name", "email", "tax_id", "order__user__username"]
    raw_id_fields = ["order"]


@admin.register(InvoiceSettings)
class InvoiceSettingsAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return not InvoiceSettings.objects.exists()
