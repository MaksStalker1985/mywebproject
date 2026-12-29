"""Панель управления контентом для группы «Администраторы»."""
import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import UserPassesTestMixin
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Count, Max, Prefetch, ProtectedError, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.generic import CreateView, DeleteView, ListView, TemplateView, UpdateView, View

from accounts import roles
from catalog.models import Product, ProductImage
from core.models import ContactMessage, HomeSettings, Page
from forum.models import Category, Subforum, Topic
from payments import invoices
from payments.diskforge import license_orders_for
from payments.forms import InvoicePaymentForm, InvoiceSettingsForm, PaymentSettingsForm
from payments.models import InvoiceSettings, Order, PaymentSettings, current_currency

from accounts.models import Role

from .forms import CategoryForm, HomeSettingsForm, PageForm, ProductForm, RoleForm, SubforumForm


log = logging.getLogger(__name__)


class StaffRequiredMixin(UserPassesTestMixin):
    """Пускает только администраторов; анонимных отправляет на вход, остальным — 403."""

    def test_func(self):
        return roles.is_admin(self.request.user)


class SuccessMessageMixin:
    success_message = ""

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, self.success_message % {"obj": self.object})
        return response


# --- Обзор ---

class IndexView(StaffRequiredMixin, TemplateView):
    template_name = "dashboard/index.html"

    def get_context_data(self, **kwargs):
        paid = Order.objects.filter(status=Order.Status.PAID)
        return super().get_context_data(
            stats={
                "games": Product.objects.filter(kind=Product.Kind.GAME).count(),
                "software": Product.objects.filter(kind=Product.Kind.SOFTWARE).count(),
                "users": User.objects.count(),
                "sales": paid.count(),
                # После смены валюты в базе есть заказы в разных валютах — выручка по каждой отдельно
                "revenue": list(paid.values("currency").annotate(total=Sum("amount")).order_by("-total")),
                "new_messages": ContactMessage.objects.filter(is_processed=False).count(),
                "downloads": Product.objects.aggregate(s=Sum("download_count"))["s"] or 0,
                "currency": current_currency(),
            },
            top_products=Product.objects.annotate(sales=Count("orders", filter=Q(orders__status="paid")))
            .order_by("-sales", "-download_count")[:5],
            recent_orders=Order.objects.select_related("user", "product")[:5],
            recent_messages=ContactMessage.objects.filter(is_processed=False)[:5],
            **kwargs,
        )


# --- Игры и ПО ---

class ProductListView(StaffRequiredMixin, ListView):
    template_name = "dashboard/product_list.html"
    paginate_by = 20

    def get_queryset(self):
        qs = (Product.objects.annotate(sales=Count("orders", filter=Q(orders__status="paid")))
              .prefetch_related("builds").order_by("-created_at"))
        if q := self.request.GET.get("q", "").strip():
            qs = qs.filter(Q(title__icontains=q) | Q(developer__icontains=q))
        if kind := self.request.GET.get("kind"):
            qs = qs.filter(kind=kind)
        return qs


class ProductFormMixin:
    """Форма продукта: передаёт пользователя (для проверки загрузки) и прикрепляет файл,
    загруженный по частям."""

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "user": self.request.user,
                "site_url": self.request.build_absolute_uri("/")}

    def get_context_data(self, **kwargs):
        upload_i18n = {
            "cancel": _("Отменить"), "pause": _("Пауза"), "resume": _("Продолжить"), "paused": _("Пауза"),
            "uploading": _("Загрузка…"), "retry": _("Нет связи — повтор…"),
            "done": _("Загружено. Нажмите «Сохранить»."), "left": _("осталось"),
            "failed": _("Не удалось загрузить файл."), "offline": _("Нет связи с сервером."),
            "lost": _("Загрузка не найдена на сервере — выберите файл ещё раз."), "http": _("Ошибка сервера"),
            "wait": _("Файл ещё загружается. Дождитесь окончания загрузки и нажмите «Сохранить»."),
            "b": _("Б"), "kb": _("КБ"), "mb": _("МБ"), "gb": _("ГБ"), "sec": _("с"), "min": _("мин"), "hour": _("ч"),
        }
        obj = getattr(self, "object", None)
        screenshots = obj.images.all() if obj else []
        testers_url = reverse("dashboard:product_testers", args=[obj.pk]) if obj and obj.pk else ""
        promo_url = reverse("dashboard:promo_shots", args=[obj.pk]) if obj and obj.pk else ""
        guides_url = reverse("dashboard:product_topics", args=[obj.pk]) if obj and obj.pk else ""
        editions_url = reverse("dashboard:product_editions", args=[obj.pk]) if obj and obj.pk else ""
        release_url = f"{reverse('dashboard:news_create')}?release={obj.pk}" if obj and obj.pk else ""
        return super().get_context_data(chunked_upload=True, upload_i18n=upload_i18n, screenshots=screenshots,
                                        testers_url=testers_url, promo_url=promo_url, guides_url=guides_url,
                                        editions_url=editions_url,
                                        release_url=release_url, **kwargs)

    def form_valid(self, form):
        old_file = ""
        if form.instance.pk:
            old_file = Product.objects.filter(pk=form.instance.pk).values_list("file", flat=True).first() or ""
        response = super().form_valid(form)
        if self.object.editions.exists():
            # Есть издания — цена продукта всегда равна самому дешёвому изданию
            old_price = form.cleaned_data.get("price")
            self.object.sync_edition_price()
            if old_price is not None and old_price != self.object.price:
                messages.info(self.request, _("Цена продукта задаётся изданиями: сейчас %(price)s %(currency)s "
                                              "(самое дешёвое). Меняйте цены в «Издания и цены».")
                              % {"price": self.object.price, "currency": self.object.currency})
        if form.upload is not None:
            from .uploads import attach_upload
            attach_upload(form.upload, self.object)
        form.save_builds(self.object)
        missing, new_key = form.save_manifest(self.object)
        if new_key:
            messages.info(self.request, _("Ссылки в манифесте ведут на /downloads/%(key)s/ — это имя подставлено в "
                                          "«Имя в адресе обновлений». Манифест: %(url)s")
                          % {"key": new_key, "url": self.request.build_absolute_uri(self.object.update_manifest_path)})
        if missing:
            messages.warning(self.request, _("Манифест обновлений ссылается на файлы, которых нет у продукта: "
                                              "%(files)s. Загрузите их в поля «Файл…» с такими же именами.")
                             % {"files": ", ".join(missing)})
        # Основной файл очищен или заменён обычной отправкой формы — старый больше не нужен
        from catalog.models import file_in_use
        if old_file and old_file != self.object.file.name and not file_in_use(old_file):
            self.object.file.storage.delete(old_file)
        if form.cleaned_data.get("screenshots"):
            from core.images import save_image
            start = (self.object.images.aggregate(m=Max("order"))["m"] or 0) + 1
            for i, processed in enumerate(form.cleaned_data["screenshots"]):
                save_image(ProductImage(product=self.object, order=start + i), processed)
        return response


class ProductCreateView(StaffRequiredMixin, ProductFormMixin, SuccessMessageMixin, CreateView):
    model = Product
    form_class = ProductForm
    template_name = "dashboard/form.html"
    success_url = reverse_lazy("dashboard:products")
    success_message = gettext_lazy("«%(obj)s» добавлен в каталог.")
    extra_context = {"heading": gettext_lazy("Новый продукт"), "back_url": reverse_lazy("dashboard:products")}


class ProductUpdateView(StaffRequiredMixin, ProductFormMixin, SuccessMessageMixin, UpdateView):
    model = Product
    form_class = ProductForm
    template_name = "dashboard/form.html"
    success_url = reverse_lazy("dashboard:products")
    success_message = gettext_lazy("Изменения в «%(obj)s» сохранены.")
    extra_context = {"back_url": reverse_lazy("dashboard:products"), "delete_url_name": "dashboard:product_delete"}


class ProductTestersView(StaffRequiredMixin, View):
    """Тестировщики продукта: кому доступны альфа- и бета-версии. Альфа-тестировщики получают и бету."""

    def _page(self, request, product, value=""):
        return render(request, "dashboard/product_testers.html", {
            "product": product,
            "alpha": product.alpha_testers.order_by("username"),
            "beta": product.beta_testers.order_by("username"),
            "value": value,
        })

    def get(self, request, pk):
        return self._page(request, get_object_or_404(Product, pk=pk))

    def post(self, request, pk):
        product = get_object_or_404(Product, pk=pk)
        stage = request.POST.get("stage")
        if stage not in ("alpha", "beta"):
            return redirect("dashboard:product_testers", pk=pk)
        lists = {"alpha": product.alpha_testers, "beta": product.beta_testers}
        if request.POST.get("action") == "remove":
            user = get_object_or_404(User, pk=request.POST.get("user"))
            lists[stage].remove(user)
            messages.info(request, _("%(user)s больше не тестировщик «%(product)s».")
                          % {"user": user.username, "product": product.title})
            return redirect("dashboard:product_testers", pk=pk)

        value = request.POST.get("user", "").strip()
        users = list(User.objects.filter(Q(username__iexact=value) | Q(email__iexact=value))[:2]) if value else []
        if len(users) != 1:
            messages.error(request, _("Пользователь «%(value)s» не найден.") % {"value": value} if not users else
                           _("Этот e-mail у нескольких пользователей — укажите имя пользователя."))
            return self._page(request, product, value)
        user = users[0]
        # Пользователь — в одном списке: перевод из беты в альфу и обратно
        lists["beta" if stage == "alpha" else "alpha"].remove(user)
        lists[stage].add(user)
        messages.success(request, (_("%(user)s — альфа-тестировщик «%(product)s».") if stage == "alpha" else
                                   _("%(user)s — бета-тестировщик «%(product)s».")) %
                         {"user": user.username, "product": product.title})
        return redirect("dashboard:product_testers", pk=pk)


class PromoShotsView(StaffRequiredMixin, View):
    """Рекламные кадры: настоящий скриншот программы в рамке окна, заголовок и преимущества на фоне
    в фирменных цветах. Картинки рисуются в браузере (canvas) в нескольких размерах; готовую можно
    скачать или добавить в галерею продукта (POST сюда же)."""

    def get(self, request, pk):
        product = get_object_or_404(Product, pk=pk)
        sources = [{"url": img.image.url, "thumb": img.thumb.url if img.thumb else img.image.url,
                    "label": img.caption or _("Скриншот %(n)s") % {"n": i}}
                   for i, img in enumerate(product.images.all(), 1) if img.image]
        if product.cover:
            sources.append({"url": product.cover.url, "thumb": product.cover.url, "label": _("Обложка")})
        defaults = {
            "title": product.title,
            "headline": product.loc_short_description,
            "subheadline": "",
            "features": product.feature_list[:3],
            "badge": f"−{product.sale.percent}%" if product.sale else "",
            "slug": product.slug,
        }
        return render(request, "dashboard/promo_shots.html", {
            "product": product, "sources": sources, "defaults": defaults})

    def post(self, request, pk):
        from django.http import JsonResponse

        from core.images import process_image, save_image

        product = get_object_or_404(Product, pk=pk)
        upload = request.FILES.get("image")
        if upload is None or upload.size > 15 * 1024 * 1024:
            return JsonResponse({"ok": False, "error": _("Нет картинки.")}, status=400)
        try:
            processed = process_image(upload)
        except ValueError:
            return JsonResponse({"ok": False, "error": _("Не удалось прочитать картинку.")}, status=400)
        last = product.images.aggregate(m=Max("order"))["m"]
        shot = save_image(ProductImage(product=product, order=(last + 1) if last is not None else 0,
                                       caption=request.POST.get("caption", "")[:200]), processed)
        return JsonResponse({"ok": True, "message": _("Добавлено в галерею продукта (скриншотов: %(n)s).")
                             % {"n": product.images.count()}, "url": shot.image.url})


class ScreenshotActionView(StaffRequiredMixin, View):
    """Удалить скриншот или сдвинуть его в галерее (вперёд/назад)."""

    def post(self, request, pk, action):
        shot = get_object_or_404(ProductImage, pk=pk)
        product = shot.product
        if action == "delete":
            shot.delete()
            messages.info(request, _("Скриншот удалён."))
        elif action in {"up", "down"}:
            shots = list(product.images.all())
            i = shots.index(shot)
            j = i - 1 if action == "up" else i + 1
            if 0 <= j < len(shots):
                shots[i], shots[j] = shots[j], shots[i]
                for order, s in enumerate(shots):
                    if s.order != order:
                        ProductImage.objects.filter(pk=s.pk).update(order=order)
        return redirect(f"{reverse('dashboard:product_edit', args=[product.pk])}#screenshots")


class ProductDeleteView(StaffRequiredMixin, DeleteView):
    model = Product
    template_name = "dashboard/confirm_delete.html"
    success_url = reverse_lazy("dashboard:products")

    def form_valid(self, form):
        try:
            response = super().form_valid(form)
        except ProtectedError:
            messages.error(self.request, _("У продукта есть заказы, удалить его нельзя. Снимите его с публикации."))
            return redirect("dashboard:product_edit", self.object.pk)
        messages.success(self.request, _("Продукт удалён."))
        return response


# --- Форум ---

class CategoryListView(StaffRequiredMixin, ListView):
    template_name = "dashboard/category_list.html"
    queryset = Category.objects.annotate(topic_count=Count("topics")).prefetch_related(
        Prefetch("subforums", queryset=Subforum.objects.annotate(topic_count=Count("topics")).order_by("order", "title"))
    ).order_by("order", "title")


class CategoryCreateView(StaffRequiredMixin, SuccessMessageMixin, CreateView):
    model = Category
    form_class = CategoryForm
    template_name = "dashboard/form.html"
    success_url = reverse_lazy("dashboard:categories")
    success_message = gettext_lazy("Главная тема «%(obj)s» создана.")
    extra_context = {"heading": gettext_lazy("Новая главная тема"), "back_url": reverse_lazy("dashboard:categories")}


class CategoryUpdateView(StaffRequiredMixin, SuccessMessageMixin, UpdateView):
    model = Category
    form_class = CategoryForm
    template_name = "dashboard/form.html"
    success_url = reverse_lazy("dashboard:categories")
    success_message = gettext_lazy("Главная тема «%(obj)s» сохранена.")
    extra_context = {"back_url": reverse_lazy("dashboard:categories"), "delete_url_name": "dashboard:category_delete"}


class CategoryDeleteView(StaffRequiredMixin, DeleteView):
    model = Category
    template_name = "dashboard/confirm_delete.html"
    success_url = reverse_lazy("dashboard:categories")


class SubforumCreateView(StaffRequiredMixin, SuccessMessageMixin, CreateView):
    model = Subforum
    form_class = SubforumForm
    template_name = "dashboard/form.html"
    success_url = reverse_lazy("dashboard:categories")
    success_message = gettext_lazy("Подтема «%(obj)s» создана.")
    extra_context = {"heading": gettext_lazy("Новая подтема"), "back_url": reverse_lazy("dashboard:categories")}

    def get_initial(self):
        return {"category": self.request.GET.get("category")}


class SubforumUpdateView(StaffRequiredMixin, SuccessMessageMixin, UpdateView):
    model = Subforum
    form_class = SubforumForm
    template_name = "dashboard/form.html"
    success_url = reverse_lazy("dashboard:categories")
    success_message = gettext_lazy("Подтема «%(obj)s» сохранена.")
    extra_context = {"back_url": reverse_lazy("dashboard:categories"), "delete_url_name": "dashboard:subforum_delete"}


class SubforumDeleteView(StaffRequiredMixin, DeleteView):
    model = Subforum
    template_name = "dashboard/confirm_delete.html"
    success_url = reverse_lazy("dashboard:categories")


class TopicListView(StaffRequiredMixin, ListView):
    template_name = "dashboard/topic_list.html"
    paginate_by = 30
    queryset = Topic.objects.select_related("category", "subforum", "author").annotate(post_count=Count("posts")).order_by(
        "-is_pinned", "-last_activity"
    )


class TopicToggleView(StaffRequiredMixin, View):
    """Закрепить/открепить или закрыть/открыть тему."""

    def post(self, request, pk, field):
        if field not in {"is_pinned", "is_locked"}:
            return redirect("dashboard:topics")
        topic = get_object_or_404(Topic, pk=pk)
        setattr(topic, field, not getattr(topic, field))
        topic.save(update_fields=[field])
        return redirect(request.POST.get("next") or "dashboard:topics")


class TopicDeleteView(StaffRequiredMixin, DeleteView):
    model = Topic
    template_name = "dashboard/confirm_delete.html"
    success_url = reverse_lazy("dashboard:topics")


# --- Обращения и заказы ---

class MessageListView(StaffRequiredMixin, ListView):
    template_name = "dashboard/message_list.html"
    paginate_by = 20

    def get_queryset(self):
        qs = ContactMessage.objects.select_related("product")
        if self.request.GET.get("show") != "all":
            qs = qs.filter(is_processed=False)
        return qs


class MessageToggleView(StaffRequiredMixin, View):
    def post(self, request, pk):
        msg = get_object_or_404(ContactMessage, pk=pk)
        msg.is_processed = not msg.is_processed
        msg.save(update_fields=["is_processed"])
        return redirect(request.POST.get("next") or "dashboard:messages")


# --- Пользователи и группы ---

class UserListView(StaffRequiredMixin, ListView):
    template_name = "dashboard/user_list.html"
    paginate_by = 30

    def get_queryset(self):
        qs = User.objects.select_related("profile").prefetch_related("groups").annotate(
            purchases=Count("orders", filter=Q(orders__status=Order.Status.PAID))
        ).order_by("-date_joined")
        if q := self.request.GET.get("q", "").strip():
            qs = qs.filter(Q(username__icontains=q) | Q(email__icontains=q))
        if role := self.request.GET.get("role"):
            qs = qs.filter(groups__name=role)
        return qs

    def get_context_data(self, **kwargs):
        all_roles = Role.objects.select_related("group").annotate(members=Count("group__user"))
        ctx = super().get_context_data(roles=all_roles, **kwargs)
        for u in ctx["page_obj"]:
            u.role = roles.get_role(u)
        return ctx


class UserRoleView(StaffRequiredMixin, View):
    """Перевод пользователя в другую группу."""

    def post(self, request, pk):
        user = get_object_or_404(User, pk=pk)
        role = Role.objects.select_related("group").filter(group__name=request.POST.get("role")).first()
        if role is None:
            messages.error(request, _("Неизвестная группа."))
        elif user == request.user:
            messages.error(request, _("Нельзя изменить собственную группу."))
        elif user.is_superuser:
            messages.error(request, _("Суперпользователь всегда остаётся администратором."))
        else:
            roles.set_role(user, role)
            messages.success(request, _("%(user)s теперь в группе «%(role)s».") % {
                "user": user.username, "role": role.display_title})
        return redirect(request.POST.get("next") or "dashboard:users")


class UserAvatarDeleteView(StaffRequiredMixin, View):
    """Удаление неподходящего аватара пользователя."""

    def post(self, request, pk):
        from accounts.avatars import delete_avatar

        user = get_object_or_404(User, pk=pk)
        delete_avatar(user)
        messages.info(request, _("Аватар пользователя %(user)s удалён.") % {"user": user.username})
        return redirect(request.POST.get("next") or "dashboard:users")


class RoleListView(StaffRequiredMixin, ListView):
    template_name = "dashboard/role_list.html"

    def get_queryset(self):
        return Role.objects.select_related("group").annotate(
            members=Count("group__user", distinct=True),
            restricted=Count("forum_access", filter=~Q(forum_access__level="write"), distinct=True),
        ).order_by("order", "pk")

    def get_context_data(self, **kwargs):
        return super().get_context_data(category_count=Category.objects.count(), **kwargs)


class RoleCreateView(StaffRequiredMixin, SuccessMessageMixin, CreateView):
    model = Role
    form_class = RoleForm
    template_name = "dashboard/role_form.html"
    success_url = reverse_lazy("dashboard:roles")
    success_message = gettext_lazy("Группа «%(obj)s» создана.")
    extra_context = {"heading": gettext_lazy("Новая группа")}


class RoleUpdateView(StaffRequiredMixin, SuccessMessageMixin, UpdateView):
    model = Role
    form_class = RoleForm
    template_name = "dashboard/role_form.html"
    success_url = reverse_lazy("dashboard:roles")
    success_message = gettext_lazy("Группа «%(obj)s» сохранена.")


class RoleDeleteView(StaffRequiredMixin, View):
    """Удаление группы: её участники переходят в группу по умолчанию."""

    template_name = "dashboard/role_delete.html"

    def dispatch(self, request, *args, **kwargs):
        self.role = get_object_or_404(Role.objects.select_related("group"), pk=kwargs["pk"])
        if not self.role.can_delete:
            messages.error(request, _("Эту группу нельзя удалить: это группа администраторов или группа по умолчанию."))
            return redirect("dashboard:role_edit", self.role.pk)
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, pk):
        return render(request, self.template_name, {
            "role": self.role, "members": self.role.group.user_set.count(), "default_role": roles.default_role(),
        })

    def post(self, request, pk):
        default = roles.default_role()
        with transaction.atomic():
            for user in list(self.role.group.user_set.all()):
                roles.set_role(user, default)
            title = self.role.display_title
            self.role.group.delete()  # каскадом удаляет Role и правила доступа к форуму
        messages.success(request, _("Группа «%(role)s» удалена, её участники перенесены в «%(default)s».") % {
            "role": title, "default": default.display_title})
        return redirect("dashboard:roles")


# --- Информационные страницы ---

class HomeSettingsView(StaffRequiredMixin, UpdateView):
    """Содержимое главной страницы: тексты на трёх языках, кнопки, картинка, какие блоки показывать."""

    form_class = HomeSettingsForm
    template_name = "dashboard/form.html"
    success_url = reverse_lazy("dashboard:home_settings")

    def get_object(self, queryset=None):
        return HomeSettings.load()

    def get_context_data(self, **kwargs):
        return super().get_context_data(heading=_("Главная страница"), back_url=reverse("dashboard:index"), **kwargs)

    def form_valid(self, form):
        messages.success(self.request, _("Главная страница сохранена."))
        return super().form_valid(form)


class PageListView(StaffRequiredMixin, ListView):
    template_name = "dashboard/page_list.html"
    queryset = Page.objects.order_by("order", "slug")


class PageCreateView(StaffRequiredMixin, SuccessMessageMixin, CreateView):
    model = Page
    form_class = PageForm
    template_name = "dashboard/form.html"
    success_url = reverse_lazy("dashboard:pages")
    success_message = gettext_lazy("Страница «%(obj)s» создана.")
    extra_context = {"heading": gettext_lazy("Новая страница"), "back_url": reverse_lazy("dashboard:pages")}


class PageUpdateView(StaffRequiredMixin, SuccessMessageMixin, UpdateView):
    model = Page
    form_class = PageForm
    template_name = "dashboard/form.html"
    success_url = reverse_lazy("dashboard:pages")
    success_message = gettext_lazy("Страница «%(obj)s» сохранена.")
    extra_context = {"back_url": reverse_lazy("dashboard:pages"), "delete_url_name": "dashboard:page_delete"}


class PageDeleteView(StaffRequiredMixin, DeleteView):
    model = Page
    template_name = "dashboard/confirm_delete.html"
    success_url = reverse_lazy("dashboard:pages")


class OrderRefundView(StaffRequiredMixin, View):
    """Возврат денег за оплаченный заказ через API платёжной системы (Paddle/Stripe).
    Доступ к скачиванию закрывается сразу; если платёжная система отклонит возврат, webhook вернёт доступ."""

    def post(self, request, pk):
        order = get_object_or_404(Order, pk=pk)
        if order.status in {Order.Status.PAID, Order.Status.REVIEW}:
            from payments.providers import get_provider
            try:
                refund_id = get_provider(order.provider).refund(order, reason=request.POST.get("reason", ""))
            except Exception as exc:
                log.exception("Возврат по заказу %s не прошёл", pk)
                messages.error(request, _("Платёжная система не приняла возврат по заказу #%(pk)s: %(err)s") % {
                    "pk": pk, "err": getattr(exc, "detail", None) or exc})
            else:
                order.mark_refunded(refund_id)
                if order.provider == "invoice":
                    messages.success(request, _("Заказ #%(pk)s отмечен как возврат, доступ к скачиванию закрыт. "
                                                "Верните деньги покупателю вручную в Payoneer.") % {"pk": pk})
                    return redirect(request.POST.get("next") or "dashboard:orders")
                messages.success(request, _("Возврат по заказу #%(pk)s отправлен в платёжную систему (%(id)s). "
                                            "Деньги вернутся покупателю, доступ к скачиванию закрыт.") % {
                    "pk": pk, "id": refund_id})
        return redirect(request.POST.get("next") or "dashboard:orders")


class OrderStatusView(StaffRequiredMixin, View):
    """Ручная смена статуса заказа: оплачен, ожидает проверки, не оплачен. Деньги при этом не переводятся."""

    def post(self, request, pk):
        order = get_object_or_404(Order.objects.select_related("invoice"), pk=pk)
        status, old = request.POST.get("status"), order.status
        back = redirect(request.POST.get("next") or "dashboard:orders")
        if status not in Order.MANUAL_STATUSES:
            messages.error(request, _("Выберите статус заказа."))
            return back
        if not order.can_set_status:
            messages.error(request, _("Деньги по заказу #%(pk)s возвращены через платёжную систему — "
                                      "статус изменить нельзя.") % {"pk": pk})
            return back
        first_payment = order.receipt_sent_at is None
        if not order.set_status(status):
            messages.info(request, _("Ничего не изменено."))
            return back
        log.info("Статус заказа %s: %s → %s (пользователь %s)", pk, old, status, request.user.pk)
        if status == Order.Status.PAID:
            if first_payment and order.provider == "invoice" and hasattr(order, "invoice"):
                invoices.notify_paid(request, order.invoice)
            messages.success(request, _("Заказ #%(pk)s оплачен: доступ к скачиванию открыт.") % {"pk": pk})
        else:
            messages.success(request, _("Заказ #%(pk)s: статус «%(status)s», доступа к скачиванию нет.") % {
                "pk": pk, "status": order.get_status_display()})
            if any(hasattr(record, "issued_license") for lic in order.licenses.all()
                   for record in license_orders_for(lic)):
                messages.warning(request, _("Лицензия DiskForge по этому заказу уже выдана — "
                                            "у покупателя она продолжит работать."))
        return back


class OrderListView(StaffRequiredMixin, ListView):
    template_name = "dashboard/order_list.html"
    paginate_by = 30

    def get_queryset(self):
        qs = Order.objects.select_related("user", "product", "bundle", "edition", "invoice").prefetch_related("licenses")
        if status := self.request.GET.get("status"):
            qs = qs.filter(status=status)
        if self.request.GET.get("provider") == "invoice":
            qs = qs.filter(provider="invoice")
        return qs

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            statuses=Order.Status.choices,
            manual_statuses=[(Order.Status.PAID, _("Оплачен")), (Order.Status.REVIEW, _("Ожидает проверки")),
                             (Order.Status.PENDING, _("Не оплачен"))],
            pending_invoices=Order.objects.filter(provider="invoice", status=Order.Status.PENDING).count(),
            **kwargs)


class OrderInvoiceView(StaffRequiredMixin, View):
    """Счёт, оплачиваемый через Payoneer: ссылка на оплату, отметка об оплате, отмена."""

    def post(self, request, pk):
        order = get_object_or_404(Order.objects.select_related("invoice", "product"), pk=pk, provider="invoice")
        invoice = order.invoice
        action = request.POST.get("action")
        back = request.POST.get("next") or reverse("dashboard:orders")
        if order.status != Order.Status.PENDING:
            messages.error(request, _("Счёт %(number)s уже не ожидает оплаты.") % {"number": invoice.number})
        elif action == "link":
            form = InvoicePaymentForm(request.POST, instance=invoice)
            if form.is_valid() and form.cleaned_data["payoneer_link"]:
                form.save()
                if invoices.notify_payment_link(request, invoice):
                    messages.success(request, _("Ссылка на оплату сохранена и отправлена на %(email)s.") % {
                        "email": invoice.email})
                else:
                    messages.warning(request, _("Ссылка сохранена, но письмо отправить не удалось."))
            else:
                messages.error(request, _("Укажите корректную ссылку Payoneer."))
        elif action == "paid":
            payment_id = request.POST.get("payment_id", "").strip()[:255] or f"payoneer-{invoice.number}"
            if order.mark_paid(payment_id):
                invoices.notify_paid(request, invoice)
                messages.success(request, _("Счёт %(number)s оплачен: покупателю открыт доступ и отправлено письмо.") % {
                    "number": invoice.number})
        elif action == "cancel":
            order.mark(Order.Status.CANCELLED)
            messages.info(request, _("Счёт %(number)s отменён.") % {"number": invoice.number})
        return redirect(back)


class PaymentMethodsView(StaffRequiredMixin, UpdateView):
    """Способы оплаты (карта, счёт) и валюта цен. Ключи Paddle вводятся на отдельной
    странице (dashboard/paddle.py) или хранятся в файле на сервере."""

    form_class = PaymentSettingsForm
    template_name = "dashboard/payment_methods.html"
    success_url = reverse_lazy("dashboard:payment_methods")

    def get_object(self, queryset=None):
        return PaymentSettings.load()

    def get_context_data(self, **kwargs):
        from payments.providers import card_provider_name, card_provider_problems

        invoice = InvoiceSettings.load()
        currency = PaymentSettings.load().currency
        return super().get_context_data(
            provider=card_provider_name(),
            paddle_mode=PaymentSettings.load().paddle_mode,
            card_problems=card_provider_problems(),
            invoice=invoice,
            invoice_ready=invoice.can_pay(currency),
            currency=currency,
            paid_products=Product.objects.filter(price__gt=0).order_by("kind", "title"),
            **kwargs)

    def post(self, request, *args, **kwargs):
        # Вторая форма страницы — способы оплаты по продуктам (галочки в таблице)
        if "product_methods" in request.POST:
            changed = 0
            for product in Product.objects.filter(price__gt=0):
                values = {f: f"{f}_{product.pk}" in request.POST for f in ("pay_card", "pay_invoice", "pay_contact")}
                if any(getattr(product, f) != v for f, v in values.items()):
                    for f, v in values.items():
                        setattr(product, f, v)
                    product.save(update_fields=list(values))
                    changed += 1
                if not any(values.values()):
                    messages.warning(request, _("У «%(title)s» выключены все способы оплаты — купить его сейчас нельзя.")
                                     % {"title": product.title})
            messages.success(request, _("Способы оплаты продуктов сохранены (изменено: %(n)s).") % {"n": changed})
            return redirect("dashboard:payment_methods")
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        old = PaymentSettings.load().currency
        response = super().form_valid(form)
        new = self.object.currency
        if not form.cleaned_data["card_enabled"] and not form.cleaned_data["invoice_enabled"]:
            messages.warning(self.request, _("Все способы оплаты выключены — купить платные продукты сейчас нельзя."))
        if old != new:
            messages.success(self.request, _("Валюта изменена: %(old)s → %(new)s. Проверьте цены продуктов — "
                                             "числа остались прежними.") % {"old": old, "new": new})
        else:
            messages.success(self.request, _("Сохранено."))
        return response


class InvoiceSettingsView(StaffRequiredMixin, UpdateView):
    form_class = InvoiceSettingsForm
    template_name = "dashboard/form.html"
    success_url = reverse_lazy("dashboard:invoice_settings")

    def get_object(self, queryset=None):
        return InvoiceSettings.load()

    def get_context_data(self, **kwargs):
        return super().get_context_data(heading=_("Счета и Payoneer"), back_url=reverse("dashboard:orders"), **kwargs)

    def form_valid(self, form):
        messages.success(self.request, _("Настройки счетов сохранены."))
        return super().form_valid(form)


# --- Новости и рассылка ---

class NewsListView(StaffRequiredMixin, ListView):
    template_name = "dashboard/news_list.html"
    paginate_by = 30

    def get_queryset(self):
        from news.models import News

        return News.objects.select_related("product")

    def get_context_data(self, **kwargs):
        from news.models import Subscriber

        return super().get_context_data(
            subscribers_total=Subscriber.objects.filter(confirmed=True).count(),
            subscribers_pending=Subscriber.objects.filter(confirmed=False).count(), **kwargs)


def _news_model():
    from news.models import News

    return News


class NewsCreateView(StaffRequiredMixin, SuccessMessageMixin, CreateView):
    from .forms import NewsForm as form_class

    template_name = "dashboard/form.html"
    success_url = reverse_lazy("dashboard:news")
    success_message = gettext_lazy("Новость «%(obj)s» опубликована.")
    extra_context = {"heading": gettext_lazy("Новая новость"), "back_url": reverse_lazy("dashboard:news")}

    def get_queryset(self):
        return _news_model().objects.all()

    def get_initial(self):
        """?release=<продукт>: черновик новости о выпуске — версия, что нового, совместимость,
        как обновиться и ссылка на продукт, на трёх языках. Публикуется после проверки."""
        initial = super().get_initial()
        product = Product.objects.filter(pk=self.request.GET.get("release") or 0).first()
        if product is None:
            return initial
        from django.utils import translation
        from django.utils.text import slugify

        initial.update({"tag": "update", "product": product.pk, "is_published": False,
                        "slug": slugify(f"{product.slug}-{product.version}")[:160]})
        for lang in ("ru", "en", "uk"):
            with translation.override(lang):
                sfx = "" if lang == "ru" else f"_{lang}"
                changelog = (getattr(product, f"changelog{sfx}") or product.changelog).strip()
                requirements = (getattr(product, f"system_requirements{sfx}") or product.system_requirements).strip()
                url = product.get_absolute_url()
                parts = [_("## Что нового"), changelog or _("- (опишите главные изменения)")]
                if requirements:
                    parts += [_("## Совместимость"), requirements]
                parts += [_("## Как обновиться"),
                          _("Если программа уже установлена, она предложит обновление сама. Или скачайте новую версию "
                            "на [странице %(title)s](%(url)s) и установите её.")
                          % {"title": product.title, "url": url}]
                initial[f"title_{lang}"] = _("%(title)s %(version)s: что нового") % {
                    "title": product.title, "version": product.version}
                initial[f"excerpt_{lang}"] = _("Вышла версия %(version)s %(title)s.") % {
                    "title": product.title, "version": product.version}
                initial[f"body_{lang}"] = "\n\n".join(parts)
        return initial


class NewsUpdateView(StaffRequiredMixin, SuccessMessageMixin, UpdateView):
    from .forms import NewsForm as form_class

    template_name = "dashboard/form.html"
    success_url = reverse_lazy("dashboard:news")
    success_message = gettext_lazy("Новость «%(obj)s» сохранена.")
    extra_context = {"back_url": reverse_lazy("dashboard:news"), "delete_url_name": "dashboard:news_delete"}

    def get_queryset(self):
        return _news_model().objects.all()


class NewsDeleteView(StaffRequiredMixin, DeleteView):
    template_name = "dashboard/confirm_delete.html"
    success_url = reverse_lazy("dashboard:news")

    def get_queryset(self):
        return _news_model().objects.all()

    def form_valid(self, form):
        image = self.object.image.name if self.object.image else ""
        response = super().form_valid(form)
        if image:
            self.object.image.storage.delete(image)
        return response


class SubscriberListView(StaffRequiredMixin, ListView):
    """Подписчики рассылки: список, выгрузка CSV (для почтового сервиса) и удаление."""
    template_name = "dashboard/subscribers.html"
    paginate_by = 50

    def get_queryset(self):
        from news.models import Subscriber

        qs = Subscriber.objects.all()
        if q := self.request.GET.get("q", "").strip():
            qs = qs.filter(email__icontains=q)
        return qs

    def get(self, request, *args, **kwargs):
        if request.GET.get("export") == "csv":
            import csv

            from django.http import HttpResponse
            from news.models import Subscriber

            response = HttpResponse(content_type="text/csv; charset=utf-8")
            response["Content-Disposition"] = 'attachment; filename="subscribers.csv"'
            writer = csv.writer(response)
            writer.writerow(["email", "language", "subscribed", "confirmed"])
            for s in Subscriber.objects.filter(confirmed=True).order_by("created_at"):
                writer.writerow([s.email, s.language, s.created_at.date().isoformat(),
                                 s.confirmed_at.date().isoformat() if s.confirmed_at else ""])
            return response
        return super().get(request, *args, **kwargs)

    def post(self, request):
        from news.models import Subscriber

        Subscriber.objects.filter(pk=request.POST.get("delete")).delete()
        messages.success(request, _("Подписчик удалён."))
        return redirect("dashboard:subscribers")


# --- Отзывы о продуктах ---

class ReviewListView(StaffRequiredMixin, ListView):
    """Отзывы: фильтр по продукту и оценке, ответ разработчика, скрыть/показать, удалить."""
    template_name = "dashboard/reviews.html"
    paginate_by = 30

    def get_queryset(self):
        from catalog.models import Review

        qs = Review.objects.select_related("product", "user")
        if product := self.request.GET.get("product"):
            qs = qs.filter(product_id=product)
        if (rating := self.request.GET.get("rating", "")).isdigit():
            qs = qs.filter(rating=int(rating))
        if self.request.GET.get("hidden"):
            qs = qs.filter(is_published=False)
        return qs

    def get_context_data(self, **kwargs):
        return super().get_context_data(products=Product.objects.order_by("title"), **kwargs)

    def post(self, request):
        from django.utils import timezone

        from catalog.models import Review

        review = get_object_or_404(Review, pk=request.POST.get("review"))
        action = request.POST.get("action")
        if action == "delete":
            review.delete()
            messages.success(request, _("Отзыв удалён."))
        elif action == "toggle":
            review.is_published = not review.is_published
            review.save(update_fields=["is_published"])
            messages.success(request, _("Отзыв показан на сайте.") if review.is_published else _("Отзыв скрыт."))
        elif action == "reply":
            review.reply = request.POST.get("reply", "").strip()[:2000]
            review.replied_at = timezone.now() if review.reply else None
            review.save(update_fields=["reply", "replied_at"])
            messages.success(request, _("Ответ сохранён."))
        return redirect(request.get_full_path())


# --- Распродажи и промокоды ---

class PromotionsView(StaffRequiredMixin, TemplateView):
    template_name = "dashboard/promotions.html"

    def get_context_data(self, **kwargs):
        from django.utils import timezone

        from payments.models import PromoCode, Sale

        codes = PromoCode.objects.prefetch_related("products").annotate(
            paid=Count("orders", filter=Q(orders__status=Order.Status.PAID)),
            revenue=Sum("orders__amount", filter=Q(orders__status=Order.Status.PAID)))
        return super().get_context_data(
            sales=Sale.objects.prefetch_related("products"), codes=codes, now=timezone.now(),
            site_url=f"{self.request.scheme}://{self.request.get_host()}", **kwargs)


def _promo_models():
    from payments.models import PromoCode, Sale

    return Sale, PromoCode


class SaleCreateView(StaffRequiredMixin, SuccessMessageMixin, CreateView):
    from .forms import SaleForm as form_class

    template_name = "dashboard/form.html"
    success_url = reverse_lazy("dashboard:promotions")
    success_message = gettext_lazy("Распродажа «%(obj)s» сохранена.")
    extra_context = {"heading": gettext_lazy("Новая распродажа"), "back_url": reverse_lazy("dashboard:promotions")}

    def get_queryset(self):
        return _promo_models()[0].objects.all()


class SaleUpdateView(StaffRequiredMixin, SuccessMessageMixin, UpdateView):
    from .forms import SaleForm as form_class

    template_name = "dashboard/form.html"
    success_url = reverse_lazy("dashboard:promotions")
    success_message = gettext_lazy("Распродажа «%(obj)s» сохранена.")
    extra_context = {"back_url": reverse_lazy("dashboard:promotions"), "delete_url_name": "dashboard:sale_delete"}

    def get_queryset(self):
        return _promo_models()[0].objects.all()


class SaleDeleteView(StaffRequiredMixin, DeleteView):
    template_name = "dashboard/confirm_delete.html"
    success_url = reverse_lazy("dashboard:promotions")

    def get_queryset(self):
        return _promo_models()[0].objects.all()


class PromoCreateView(StaffRequiredMixin, SuccessMessageMixin, CreateView):
    from .forms import PromoCodeForm as form_class

    template_name = "dashboard/form.html"
    success_url = reverse_lazy("dashboard:promotions")
    success_message = gettext_lazy("Промокод %(obj)s сохранён.")
    extra_context = {"heading": gettext_lazy("Новый промокод"), "back_url": reverse_lazy("dashboard:promotions")}

    def get_queryset(self):
        return _promo_models()[1].objects.all()


class PromoUpdateView(StaffRequiredMixin, SuccessMessageMixin, UpdateView):
    from .forms import PromoCodeForm as form_class

    template_name = "dashboard/form.html"
    success_url = reverse_lazy("dashboard:promotions")
    success_message = gettext_lazy("Промокод %(obj)s сохранён.")
    extra_context = {"back_url": reverse_lazy("dashboard:promotions"), "delete_url_name": "dashboard:promo_delete"}

    def get_queryset(self):
        return _promo_models()[1].objects.all()


class PromoDeleteView(StaffRequiredMixin, DeleteView):
    template_name = "dashboard/confirm_delete.html"
    success_url = reverse_lazy("dashboard:promotions")

    def get_queryset(self):
        return _promo_models()[1].objects.all()


class FestiveSettingsView(StaffRequiredMixin, UpdateView):
    """Праздничная анимация сайта: снег, пасхальные яйца, сердца, конфетти…"""

    template_name = "dashboard/form.html"
    success_url = reverse_lazy("dashboard:festive")

    def get_form_class(self):
        from .forms import FestiveForm

        return FestiveForm

    def get_object(self, queryset=None):
        return HomeSettings.load()

    def get_context_data(self, **kwargs):
        return super().get_context_data(heading=_("Праздничное оформление"), back_url=reverse("dashboard:index"),
                                        **kwargs)

    def form_valid(self, form):
        messages.success(self.request, _("Праздничное оформление сохранено."))
        return super().form_valid(form)


# --- Издания продукта (Personal, Technician…) со своей ценой ---

class ProductEditionListView(StaffRequiredMixin, View):
    def get(self, request, pk):
        product = get_object_or_404(Product, pk=pk)
        return render(request, "dashboard/product_editions.html", {
            "product": product, "editions": product.editions.annotate(paid=Count("orders", filter=Q(orders__status="paid")))})


class _EditionFormMixin(StaffRequiredMixin):
    template_name = "dashboard/form.html"

    def get_form_class(self):
        from .forms import ProductEditionForm

        return ProductEditionForm

    def get_success_url(self):
        return reverse("dashboard:product_editions", args=[self.object.product_id])

    def get_context_data(self, **kwargs):
        product = getattr(self, "product", None) or self.object.product
        return super().get_context_data(back_url=reverse("dashboard:product_editions", args=[product.pk]), **kwargs)


class ProductEditionCreateView(_EditionFormMixin, SuccessMessageMixin, CreateView):
    success_message = gettext_lazy("Издание «%(obj)s» сохранено.")

    def dispatch(self, request, *args, **kwargs):
        self.product = get_object_or_404(Product, pk=kwargs["pk"])
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "product": self.product}

    def get_initial(self):
        # Первое издание — сразу «по умолчанию» и с текущей ценой продукта
        first = not self.product.editions.exists()
        return {"is_default": first, "price": self.product.price if first else None,
                "order": (self.product.editions.count() + 1) * 10}

    def get_context_data(self, **kwargs):
        return super().get_context_data(heading=_("Новое издание: %(product)s") % {"product": self.product.title},
                                        **kwargs)

    def form_valid(self, form):
        form.instance.product = self.product
        return super().form_valid(form)


class ProductEditionUpdateView(_EditionFormMixin, SuccessMessageMixin, UpdateView):
    success_message = gettext_lazy("Издание «%(obj)s» сохранено.")
    extra_context = {"delete_url_name": "dashboard:product_edition_delete"}

    def get_queryset(self):
        from catalog.models import ProductEdition

        return ProductEdition.objects.select_related("product")


class ProductEditionDeleteView(StaffRequiredMixin, DeleteView):
    template_name = "dashboard/confirm_delete.html"

    def get_queryset(self):
        from catalog.models import ProductEdition

        return ProductEdition.objects.select_related("product")

    def get_success_url(self):
        return reverse("dashboard:product_editions", args=[self.object.product_id])


# --- Разделы продукта под поисковые запросы ---

class ProductTopicListView(StaffRequiredMixin, View):
    def get(self, request, pk):
        product = get_object_or_404(Product, pk=pk)
        return render(request, "dashboard/product_topics.html", {"product": product, "topics": product.topics.all()})


class _TopicFormMixin(StaffRequiredMixin):
    template_name = "dashboard/form.html"

    def get_form_class(self):
        from .forms import ProductTopicForm

        return ProductTopicForm

    def get_success_url(self):
        return reverse("dashboard:product_topics", args=[self.object.product_id])

    def get_context_data(self, **kwargs):
        product = getattr(self, "product", None) or self.object.product
        return super().get_context_data(back_url=reverse("dashboard:product_topics", args=[product.pk]), **kwargs)


class ProductTopicCreateView(_TopicFormMixin, SuccessMessageMixin, CreateView):
    success_message = gettext_lazy("Раздел «%(obj)s» сохранён.")

    def dispatch(self, request, *args, **kwargs):
        self.product = get_object_or_404(Product, pk=kwargs["pk"])
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "product": self.product}

    def get_context_data(self, **kwargs):
        return super().get_context_data(heading=_("Новый раздел: %(product)s") % {"product": self.product.title},
                                        **kwargs)

    def form_valid(self, form):
        form.instance.product = self.product
        return super().form_valid(form)


class ProductTopicUpdateView(_TopicFormMixin, SuccessMessageMixin, UpdateView):
    success_message = gettext_lazy("Раздел «%(obj)s» сохранён.")
    extra_context = {"delete_url_name": "dashboard:product_topic_delete"}

    def get_queryset(self):
        from catalog.models import ProductTopic

        return ProductTopic.objects.select_related("product")


class ProductTopicDeleteView(StaffRequiredMixin, DeleteView):
    template_name = "dashboard/confirm_delete.html"

    def get_queryset(self):
        from catalog.models import ProductTopic

        return ProductTopic.objects.all()

    def get_success_url(self):
        return reverse("dashboard:product_topics", args=[self.object.product_id])


class CatalogTextsView(StaffRequiredMixin, UpdateView):
    """Тексты разделов каталога: «Все продукты», «Программы», «Игры»."""

    template_name = "dashboard/form.html"
    success_url = reverse_lazy("dashboard:catalog_texts")

    def get_form_class(self):
        from .forms import CatalogTextsForm

        return CatalogTextsForm

    def get_object(self, queryset=None):
        from core.models import CatalogTexts

        return CatalogTexts.load()

    def get_context_data(self, **kwargs):
        return super().get_context_data(heading=_("Тексты каталога"), back_url=reverse("dashboard:index"), **kwargs)

    def form_valid(self, form):
        messages.success(self.request, _("Тексты каталога сохранены."))
        return super().form_valid(form)


class PressKitView(StaffRequiredMixin, UpdateView):
    """Страница «Для прессы»: о разработчике, e-mail, ключи для обзоров, условия использования материалов."""

    template_name = "dashboard/form.html"
    success_url = reverse_lazy("dashboard:press")

    def get_form_class(self):
        from .forms import PressKitForm

        return PressKitForm

    def get_object(self, queryset=None):
        from core.models import PressKitSettings

        return PressKitSettings.load()

    def get_context_data(self, **kwargs):
        return super().get_context_data(heading=_("Для прессы"), back_url=reverse("dashboard:index"), **kwargs)

    def form_valid(self, form):
        messages.success(self.request, _("Пресс-кит сохранён."))
        return super().form_valid(form)


# --- Продвижение: аналитика, UTM-ссылки, источники продаж ---

class MarketingView(StaffRequiredMixin, UpdateView):
    template_name = "dashboard/marketing.html"
    success_url = reverse_lazy("dashboard:marketing")
    DAYS = (30, 90, 365)

    def get_form_class(self):
        from .forms import MarketingForm

        return MarketingForm

    def get_object(self, queryset=None):
        from core.models import MarketingSettings

        return MarketingSettings.load()

    def get_context_data(self, **kwargs):
        import datetime

        from django.utils import timezone

        from news.models import Subscriber

        try:
            days = int(self.request.GET.get("days", 90))
        except ValueError:
            days = 90
        days = days if days in self.DAYS else 90
        since = timezone.now() - datetime.timedelta(days=days)
        paid = Order.objects.filter(status=Order.Status.PAID, paid_at__gte=since)
        rows = list(paid.values("utm_source", "utm_medium", "utm_campaign", "currency")
                    .annotate(orders=Count("pk"), revenue=Sum("amount")).order_by("-orders", "-revenue"))
        subs = dict(Subscriber.objects.filter(created_at__gte=since, confirmed=True)
                    .values_list("source").annotate(n=Count("pk")))
        sources = {r["utm_source"] for r in rows}
        sub_only = sorted(((src, n) for src, n in subs.items() if src not in sources), key=lambda x: -x[1])
        for r in rows:
            r["subscribers"] = subs.get(r["utm_source"], 0)
        return super().get_context_data(
            heading=_("Продвижение"), rows=rows, sub_only=sub_only, days=days, day_choices=self.DAYS,
            products=Product.objects.filter(is_published=True).order_by("title"),
            site_url=f"{self.request.scheme}://{self.request.get_host()}", **kwargs)

    def form_valid(self, form):
        messages.success(self.request, _("Настройки продвижения сохранены."))
        return super().form_valid(form)


# --- Письма подписчикам ---

def _campaign_model():
    from news.models import Campaign

    return Campaign


def _base_url(request):
    return request.build_absolute_uri("/").rstrip("/")


class CampaignListView(StaffRequiredMixin, ListView):
    template_name = "dashboard/campaigns.html"
    paginate_by = 30

    def get_queryset(self):
        return _campaign_model().objects.annotate(delivered=Count("deliveries"))

    def get_context_data(self, **kwargs):
        from news.models import Subscriber

        return super().get_context_data(subscribers=Subscriber.objects.filter(confirmed=True).count(), **kwargs)


class CampaignCreateView(StaffRequiredMixin, SuccessMessageMixin, CreateView):
    template_name = "dashboard/form.html"
    success_message = gettext_lazy("Письмо «%(obj)s» сохранено. Проверьте его и отправьте.")
    extra_context = {"heading": gettext_lazy("Новое письмо подписчикам"), "back_url": reverse_lazy("dashboard:campaigns")}

    def get_form_class(self):
        from .forms import CampaignForm

        return CampaignForm

    def get_initial(self):
        """?news=<id> — письмо о новости: заголовок, краткий текст и кнопка «Читать полностью»."""
        from django.utils import translation

        from news.models import News

        news = News.objects.filter(pk=self.request.GET.get("news") or 0).first()
        if news is None:
            return {}
        initial = {"news": news, "slug": news.slug[:60], "button_url": reverse("news:detail", args=[news.slug])[3:]}
        for lang in ("ru", "en", "uk"):
            title, excerpt = getattr(news, f"title_{lang}"), getattr(news, f"excerpt_{lang}")
            if lang == "ru" or title:
                with translation.override(lang):
                    initial[f"subject_{lang}"] = title
                    initial[f"body_{lang}"] = excerpt or title
                    initial[f"button_text_{lang}"] = _("Читать полностью")
        return initial

    def get_success_url(self):
        return reverse("dashboard:campaign", args=[self.object.pk])

    def get_queryset(self):
        return _campaign_model().objects.all()


class CampaignUpdateView(StaffRequiredMixin, SuccessMessageMixin, UpdateView):
    template_name = "dashboard/form.html"
    success_message = gettext_lazy("Письмо «%(obj)s» сохранено.")
    extra_context = {"back_url": reverse_lazy("dashboard:campaigns"), "delete_url_name": "dashboard:campaign_delete"}

    def get_form_class(self):
        from .forms import CampaignForm

        return CampaignForm

    def get_success_url(self):
        return reverse("dashboard:campaign", args=[self.object.pk])

    def get_queryset(self):
        return _campaign_model().objects.all()


class CampaignDeleteView(StaffRequiredMixin, DeleteView):
    template_name = "dashboard/confirm_delete.html"
    success_url = reverse_lazy("dashboard:campaigns")

    def get_queryset(self):
        return _campaign_model().objects.all()


class CampaignDetailView(StaffRequiredMixin, View):
    """Предпросмотр на трёх языках, тестовое письмо себе и отправка подписчикам порциями."""

    def _context(self, campaign):
        from news import campaigns

        lang = self.request.GET.get("lang", "ru")
        lang = lang if lang in ("ru", "en", "uk") else "ru"
        msg, html = campaigns.build(campaign, lang, _base_url(self.request))
        return {"campaign": campaign, "lang": lang, "subject": msg.subject, "html": html,
                "remaining": campaigns.recipients(campaign).count(),
                "delivered": campaign.deliveries.count(), "failed": campaign.deliveries.exclude(error="").count(),
                "batch": campaigns.BATCH}

    def get(self, request, pk):
        campaign = get_object_or_404(_campaign_model(), pk=pk)
        return render(request, "dashboard/campaign.html", self._context(campaign))

    def post(self, request, pk):
        from news import campaigns

        campaign = get_object_or_404(_campaign_model(), pk=pk)
        if "test" in request.POST:
            if not request.user.email:
                messages.error(request, _("У вашей учётной записи нет e-mail — укажите его в профиле."))
            else:
                for lang in ("ru", "en", "uk"):
                    if lang == "ru" or campaign.text("subject", lang) != campaign.subject_ru:
                        msg, _html = campaigns.build(campaign, lang, _base_url(request), to=request.user.email)
                        msg.subject = f"[TEST {lang.upper()}] {msg.subject}"
                        try:
                            msg.send()
                        except Exception:
                            log.exception("Тестовое письмо не ушло")
                            messages.error(request, _("Не удалось отправить тестовое письмо. Проверьте настройки почты."))
                            return redirect("dashboard:campaign", pk)
                messages.success(request, _("Тестовое письмо отправлено на %(email)s.") % {"email": request.user.email})
        elif "send" in request.POST:
            if request.POST.get("confirm") != "yes":
                messages.error(request, _("Отметьте подтверждение отправки."))
            else:
                sent, failed, remaining = campaigns.send_batch(campaign, _base_url(request))
                text = _("Отправлено писем: %(sent)s.") % {"sent": sent}
                if failed:
                    text += " " + _("Не ушло: %(n)s.") % {"n": failed}
                if remaining:
                    text += " " + _("Осталось: %(n)s — нажмите «Продолжить отправку».") % {"n": remaining}
                (messages.warning if failed else messages.success)(request, text)
        return redirect("dashboard:campaign", pk)
