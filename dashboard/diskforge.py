"""Заказ DiskForge: новый (заявка по почте), правка условий до выдачи и перевыпуск выданной лицензии.
Выдаёт лицензию по-прежнему администратор отдельным действием — после проверки оплаты."""
import uuid

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import reverse_lazy
from django.utils.translation import gettext as _
from django.views import View

from diskforge_licensing.models import FEATURES, LicenseOrder
from diskforge_licensing.services import audit
from payments import diskforge

from .views import StaffRequiredMixin

LIST_URL = reverse_lazy("admin:diskforge_licensing_licenseorder_changelist")
# Что переходит в перевыпуск; меняют обычно срок, список компьютеров или код
REISSUE_FIELDS = ("customer", "email", "customer_kind", "company", "edition", "machine_id", "corporate_machines",
                  "expires_on", "lifetime_upgrades", "updates_until", "features", "currency", "payment_reference")


class LicenseOrderForm(forms.ModelForm):
    features = forms.MultipleChoiceField(label="Разрешённые функции", choices=[(f, f) for f in FEATURES],
                                         initial=list(FEATURES),
                                         widget=forms.CheckboxSelectMultiple)

    class Meta:
        model = LicenseOrder
        fields = ["edition", "expires_on", "lifetime_upgrades", "updates_until", "customer", "email", "customer_kind",
                  "company", "machine_id", "corporate_machines", "payment_reference", "amount", "currency", "features"]
        widgets = {"expires_on": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                   "updates_until": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                   "corporate_machines": forms.Textarea(attrs={"rows": 6})}


class LicenseOrderFormView(StaffRequiredMixin, View):
    def _permit(self, name):
        if not self.request.user.has_perm(f"diskforge_licensing.{name}_licenseorder"):
            raise PermissionDenied(_("Нет прав на лицензии DiskForge."))

    def _source(self):
        """Выданная лицензия, вместо которой оформляется новая (?reissue=<заказ DiskForge>)."""
        pk = self.request.GET.get("reissue", "")
        if not pk:
            return None
        if not (pk.isascii() and pk.isdigit() and len(pk) < 16):
            raise PermissionDenied
        return get_object_or_404(LicenseOrder, pk=pk, issued_license__isnull=False)

    def _page(self, form, obj, source):
        heading = str(obj) if obj else (_("Перевыпуск: %(order)s") % {"order": source}) if source \
            else _("Новый заказ DiskForge")
        return TemplateResponse(self.request, "dashboard/form.html", {
            "form": form, "object": obj, "heading": heading, "back_url": LIST_URL})

    def _open(self, pk):
        self._permit("change" if pk else "add")
        source = None if pk else self._source()
        obj = get_object_or_404(LicenseOrder.objects.select_for_update(), pk=pk) if pk else None
        initial = {f: getattr(source, f) for f in REISSUE_FIELDS} if source else None
        return obj, source, initial

    @transaction.atomic
    def get(self, request, pk=None):
        obj, source, initial = self._open(pk)
        return self._page(LicenseOrderForm(instance=obj, initial=initial), obj, source)

    @transaction.atomic
    def post(self, request, pk=None):
        obj, source, initial = self._open(pk)
        instance = obj or LicenseOrder(external_order_id=diskforge.reissue_id(source) if source
                                       else f"manual-{uuid.uuid4().hex[:10]}")
        form = LicenseOrderForm(request.POST, instance=instance, initial=initial)
        if not form.is_valid():
            return self._page(form, obj, source)
        self.object = form.save()
        audit(self.object, request.user, "order_edited" if obj else "order_created", fields=form.changed_data,
              **({"reissue_of": source.external_order_id} if source else {}))
        messages.success(request, _("Заказ DiskForge сохранён. Лицензия будет готова после подтверждения оплаты."))
        return redirect(LIST_URL)
