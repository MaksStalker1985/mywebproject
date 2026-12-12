"""Панель → Лицензии и подписки: справочники (типы и группы подписок, сроки, условия обновлений),
наборы продуктов и лицензии покупателей. Справочники устроены одинаково — общий список и форма."""
from django import forms
from django.contrib import messages
from django.db.models import ProtectedError, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views import View

from catalog.models import (LicenseTerm, LicenseUpdatePolicy, ProductBundle, SubscriptionGroup,
                            SubscriptionType)

from .views import StaffRequiredMixin


def _textareas(*names, rows=4):
    return {f"{n}{sfx}": forms.Textarea(attrs={"rows": rows}) for n in names for sfx in ("", "_en", "_uk")}


class SubscriptionTypeForm(forms.ModelForm):
    class Meta:
        model = SubscriptionType
        fields = ["name", "name_en", "name_uk", "group", "term", "updates", "devices",
                  "description", "description_en", "description_uk", "features", "features_en", "features_uk",
                  "order", "is_active"]
        widgets = _textareas("features")


class SubscriptionGroupForm(forms.ModelForm):
    class Meta:
        model = SubscriptionGroup
        fields = ["name", "name_en", "name_uk", "description", "description_en", "description_uk", "order"]


class LicenseTermForm(forms.ModelForm):
    class Meta:
        model = LicenseTerm
        fields = ["name", "name_en", "name_uk", "period", "period_count", "auto_renew", "order", "is_active"]

    def clean(self):
        data = super().clean()
        if data.get("auto_renew") and not data.get("period"):
            self.add_error("auto_renew", _("Автопродление возможно только у срочной лицензии — укажите срок."))
        return data


class LicenseUpdatePolicyForm(forms.ModelForm):
    class Meta:
        model = LicenseUpdatePolicy
        fields = ["name", "name_en", "name_uk", "order"]


class ProductBundleForm(forms.ModelForm):
    class Meta:
        model = ProductBundle
        fields = ["title", "title_en", "title_uk", "slug", "products", "price", "subscription_type", "term",
                  "short_description", "short_description_en", "short_description_uk",
                  "description", "description_en", "description_uk", "order", "is_published"]
        widgets = {"products": forms.CheckboxSelectMultiple, **_textareas("description", rows=6)}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from catalog.models import Product

        self.fields["products"].queryset = Product.objects.filter(price__gt=0).order_by("title")

    def clean_products(self):
        products = self.cleaned_data["products"]
        if len(products) < 2:
            raise forms.ValidationError(_("В наборе должно быть хотя бы два продукта."))
        return products


def _term(t):
    if t.is_perpetual:
        return _("бессрочно")
    unit = {"day": _("дн."), "month": _("мес."), "year": _("г.")}.get(t.period, t.period)
    return f"{t.period_count} {unit}"


# Справочник: модель, форма, заголовки, колонки списка (название, функция значения)
SECTIONS = {
    "types": {
        "model": SubscriptionType, "form": SubscriptionTypeForm, "icon": "🎫",
        "title": gettext_lazy("Типы подписок"), "one": gettext_lazy("тип подписки"),
        "help": gettext_lazy("Personal, Technician, Business… Название и условия меняются здесь — для всех продуктов "
                             "сразу. У продукта издание этого типа задаёт свою цену (Продукт → 💶 Издания и цены)."),
        "columns": [(gettext_lazy("Группа"), lambda o: o.group.name if o.group else "—"),
                    (gettext_lazy("Срок"), lambda o: o.term.name if o.term else "—"),
                    (gettext_lazy("Изданий"), lambda o: o.editions.count())],
        "select": ["group", "term"],
    },
    "groups": {
        "model": SubscriptionGroup, "form": SubscriptionGroupForm, "icon": "🗂",
        "title": gettext_lazy("Группы подписок"), "one": gettext_lazy("группа подписок"),
        "help": gettext_lazy("Например, «Для дома» и «Для бизнеса»: на странице продукта издания показываются "
                             "под заголовками групп."),
        "columns": [(gettext_lazy("Типов"), lambda o: o.types.count())],
    },
    "terms": {
        "model": LicenseTerm, "form": LicenseTermForm, "icon": "⏳",
        "title": gettext_lazy("Сроки лицензий"), "one": gettext_lazy("срок лицензии"),
        "help": gettext_lazy("Бессрочная, на год, подписка на месяц… По окончании срока скачивание закрывается. "
                             "С автопродлением оплата картой (Paddle) списывается каждый период, пока покупатель "
                             "не отменит подписку в кабинете; при оплате по счёту — один период."),
        "columns": [(gettext_lazy("Срок"), _term),
                    (gettext_lazy("Автопродление"), lambda o: "🔁" if o.auto_renew else "—")],
    },
    "updates": {
        "model": LicenseUpdatePolicy, "form": LicenseUpdatePolicyForm, "icon": "⬆",
        "title": gettext_lazy("Условия обновлений"), "one": gettext_lazy("условия обновлений"),
        "help": gettext_lazy("Строка в блоке «Что входит в лицензию», например «Все будущие обновления бесплатно»."),
        "columns": [],
    },
    "bundles": {
        "model": ProductBundle, "form": ProductBundleForm, "icon": "📦",
        "title": gettext_lazy("Наборы продуктов"), "one": gettext_lazy("набор продуктов"),
        "help": gettext_lazy("Группа продуктов за одну цену: покупатель получает лицензии на все продукты набора. "
                             "Страница набора — /catalog/bundles/<адрес>/, он показывается на странице цен и "
                             "у каждого продукта набора."),
        "columns": [(gettext_lazy("Продукты"), lambda o: " + ".join(p.title for p in o.products.all())),
                    (gettext_lazy("Цена"), lambda o: f"{o.price:g} {o.currency}"),
                    (gettext_lazy("Статус"), lambda o: _("опубликован") if o.is_published else _("черновик"))],
        "prefetch": ["products"],
    },
}


def _tabs():
    return [(key, s["icon"], s["title"]) for key, s in SECTIONS.items()]


def _section(key):
    section = SECTIONS.get(key)
    if section is None:
        from django.http import Http404

        raise Http404
    return section


class CatalogListView(StaffRequiredMixin, View):
    def get(self, request, section="types"):
        s = _section(section)
        qs = s["model"].objects.all()
        if s.get("select"):
            qs = qs.select_related(*s["select"])
        if s.get("prefetch"):
            qs = qs.prefetch_related(*s["prefetch"])
        rows = [(obj, [fn(obj) for _label, fn in s["columns"]]) for obj in qs]
        return render(request, "dashboard/licensing_list.html", {
            "section": section, "s": s, "rows": rows, "tabs": _tabs(),
            "columns": [label for label, _fn in s["columns"]],
        })


class CatalogFormView(StaffRequiredMixin, View):
    def _get(self, section, pk):
        s = _section(section)
        obj = get_object_or_404(s["model"], pk=pk) if pk else None
        return s, obj

    def _render(self, request, section, s, form, obj):
        return render(request, "dashboard/form.html", {
            "form": form, "object": obj,
            "heading": (str(obj) if obj else _("Новый объект: %(what)s") % {"what": s["one"]}),
            "back_url": reverse("dashboard:licensing", args=[section]),
            "delete_url": reverse("dashboard:licensing_delete", args=[section, obj.pk]) if obj else "",
        })

    def get(self, request, section, pk=None):
        s, obj = self._get(section, pk)
        return self._render(request, section, s, s["form"](instance=obj), obj)

    def post(self, request, section, pk=None):
        s, obj = self._get(section, pk)
        form = s["form"](request.POST, instance=obj)
        if form.is_valid():
            saved = form.save()
            messages.success(request, _("Сохранено: «%(obj)s».") % {"obj": saved})
            return redirect("dashboard:licensing", section)
        return self._render(request, section, s, form, obj)


class CatalogDeleteView(StaffRequiredMixin, View):
    def get(self, request, section, pk):
        s = _section(section)
        return render(request, "dashboard/confirm_delete.html", {"object": get_object_or_404(s["model"], pk=pk)})

    def post(self, request, section, pk):
        s = _section(section)
        obj = get_object_or_404(s["model"], pk=pk)
        try:
            obj.delete()
        except ProtectedError:
            messages.error(request, _("«%(obj)s» используется (в изданиях продуктов или заказах) — сначала уберите "
                                      "его там или снимите галочку «используется».") % {"obj": obj})
            return redirect("dashboard:licensing", section)
        messages.success(request, _("Удалено: «%(obj)s».") % {"obj": obj})
        return redirect("dashboard:licensing", section)


class CustomerLicensesView(StaffRequiredMixin, View):
    """Лицензии покупателей: срок, автопродление, отзыв и восстановление вручную."""

    def get(self, request):
        from django.core.paginator import Paginator

        from payments.models import License

        qs = License.objects.select_related("user", "product", "bundle", "order").order_by("-created_at")
        q = request.GET.get("q", "").strip()
        if q:
            from payments.models import normalize_license_key

            qs = qs.filter(Q(user__username__icontains=q) | Q(user__email__icontains=q) | Q(product__title__icontains=q)
                           | Q(subscription_id__icontains=q) | Q(key__icontains=normalize_license_key(q) or q.upper()))
        state = request.GET.get("state", "")
        if state == "active":
            qs = qs.active()
        elif state == "subscriptions":
            qs = qs.filter(auto_renew=True)
        elif state == "expired":
            from django.utils import timezone

            qs = qs.filter(expires_at__lte=timezone.now())
        elif state == "revoked":
            qs = qs.filter(revoked=True)
        page = Paginator(qs, 50).get_page(request.GET.get("page"))
        return render(request, "dashboard/licenses.html", {
            "page_obj": page, "q": q, "state": state, "tabs": _tabs(), "section": "licenses"})

    def post(self, request):
        from payments.models import License

        lic = get_object_or_404(License, pk=request.POST.get("license"))
        action = request.POST.get("action")
        if action == "revoke":
            lic.revoked = True
        elif action == "restore":
            lic.revoked = False
        elif action == "reset":
            lic.activations.all().delete()
        lic.save(update_fields=["revoked"])
        messages.success(request, _("Лицензия обновлена."))
        return redirect(request.META.get("HTTP_REFERER") or reverse("dashboard:licenses"))
