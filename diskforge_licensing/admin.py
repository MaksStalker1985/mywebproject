import logging

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpResponse
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html

from .models import AuditEvent, IssuedLicense, LicenseOrder
from .services import audit, confirm_payment_and_issue
from .signing import activation_code

logger = logging.getLogger(__name__)


@admin.register(LicenseOrder)
class LicenseOrderAdmin(admin.ModelAdmin):
    list_display = ("external_order_id", "customer", "email", "edition", "lifetime_upgrades", "payment_status", "license_link", "created_at")
    list_filter = ("payment_status", "edition", "lifetime_upgrades")
    search_fields = ("external_order_id", "customer", "email", "company", "payment_reference")
    readonly_fields = ("payment_status", "verified_by", "verified_at", "license_link", "created_at", "updated_at")
    actions = ("verify_and_issue",)
    fieldsets = (
        ("Заказ и проверка оплаты", {"fields": ("external_order_id", "amount", "currency", "payment_reference", "payment_status", "verified_by", "verified_at")}),
        ("Клиент", {"fields": ("customer", "email", "customer_kind", "company")}),
        ("Условия лицензии", {"fields": ("edition", "machine_id", "corporate_machines", "expires_on", "lifetime_upgrades", "updates_until", "features")}),
        ("Результат", {"fields": ("license_link", "created_at", "updated_at")}),
    )

    @admin.display(description="Лицензия")
    def license_link(self, obj):
        if not obj or not obj.pk:
            return "—"
        try:
            issued = obj.issued_license
        except IssuedLicense.DoesNotExist:
            return "Не выдана"
        url = reverse(f"{self.admin_site.name}:diskforge_licensing_issuedlicense_change", args=(issued.pk,))
        return format_html('<a href="{}">{}</a>', url, str(issued.pk))

    def get_readonly_fields(self, request, obj=None):
        if obj and IssuedLicense.objects.filter(order=obj).exists():
            return tuple(field.name for field in self.model._meta.fields) + ("license_link",)
        return self.readonly_fields

    def has_delete_permission(self, request, obj=None):
        return False

    def has_verify_payment_permission(self, request):
        return request.user.has_perms(("diskforge_licensing.change_licenseorder", "diskforge_licensing.verify_payment", "diskforge_licensing.issue_license"))

    @admin.action(description="Подтвердить проверенную оплату и выдать лицензию", permissions=("verify_payment",))
    def verify_and_issue(self, request, queryset):
        if request.method != "POST":
            raise PermissionDenied
        if request.POST.get("confirm_issue") != "yes":
            return TemplateResponse(request, "admin/diskforge_licensing/confirm_issue.html", {
                **self.admin_site.each_context(request), "title": "Подтверждение оплаты и выдача лицензий",
                "orders": queryset, "action_checkbox_name": admin.helpers.ACTION_CHECKBOX_NAME,
                "opts": self.model._meta,
            })
        for order_id in queryset.values_list("pk", flat=True):
            try:
                issued, created = confirm_payment_and_issue(order_id, actor=request.user)
                self.message_user(request, f"Лицензия {issued.pk}: {'выдана' if created else 'уже была выдана; повторно не создаётся'}.", messages.SUCCESS)
            except ValidationError as error:
                self.message_user(request, "; ".join(error.messages), messages.ERROR)
            except PermissionDenied:
                raise
            except Exception as error:
                # Do not include private-key paths, key material or customer payloads in the browser/logs.
                logger.error("DiskForge issuance failed: order=%s error_type=%s", order_id, type(error).__name__)
                self.message_user(request, "Выдача не выполнена. Проверьте серверные настройки ключа и журнал ошибок; оплата не отмечена подтверждённой.", messages.ERROR)


@admin.register(IssuedLicense)
class IssuedLicenseAdmin(admin.ModelAdmin):
    list_display = ("id", "order", "created_by", "created_at")
    search_fields = ("id", "order__external_order_id", "order__customer", "order__email")
    readonly_fields = ("id", "order", "created_by", "created_at", "license_sha256", "snapshot", "download_links", "activation")
    fields = readonly_fields

    @admin.display(description="Файлы для клиента")
    def download_links(self, obj):
        if not obj or not obj.pk:
            return "—"
        base = f"{self.admin_site.name}:diskforge_license_download"
        return format_html('<a href="{}">Скачать .license</a> · <a href="{}">Скачать код активации</a>', reverse(base, args=(obj.pk, "license")), reverse(base, args=(obj.pk, "activation")))

    @admin.display(description="Код активации")
    def activation(self, obj):
        return format_html('<textarea rows="8" cols="90" readonly>{}</textarea>', activation_code(obj.license_text)) if obj else "—"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_urls(self):
        return [path("<uuid:pk>/download/<str:kind>/", self.admin_site.admin_view(self.download), name="diskforge_license_download")] + super().get_urls()

    def download(self, request, pk, kind):
        if not request.user.has_perm("diskforge_licensing.view_issuedlicense"):
            raise PermissionDenied
        if request.method != "GET" or kind not in ("license", "activation"):
            raise Http404
        issued = self.get_object(request, str(pk))
        if issued is None:
            raise Http404
        if issued.order.payment_status != LicenseOrder.PaymentStatus.PAID:
            raise PermissionDenied("Выдача файлов разрешена только для оплаченного заказа.")
        body = issued.license_text if kind == "license" else activation_code(issued.license_text) + "\n"
        extension = "license" if kind == "license" else "activation.txt"
        audit(issued.order, request.user, "license_downloaded", license_id=str(issued.pk), format=kind)
        response = HttpResponse(body.encode("ascii"), content_type="application/octet-stream")
        response["Content-Disposition"] = f'attachment; filename="DiskForge-{issued.pk}.{extension}"'
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response


@admin.register(AuditEvent)
class AuditEventAdmin(admin.ModelAdmin):
    list_display = ("created_at", "event", "order", "actor_name")
    list_filter = ("event",)
    search_fields = ("order__external_order_id", "actor_name")
    readonly_fields = tuple(field.name for field in AuditEvent._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
