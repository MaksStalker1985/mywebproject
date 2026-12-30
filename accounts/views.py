from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Max, Q, Sum
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST
from django.utils import timezone
from django.utils.translation import gettext as _

from catalog.models import Product
from payments.models import Order

from . import roles
from .avatars import AvatarForm, delete_avatar, save_avatar
from .forms import SignUpForm


def _safe_next(request):
    """Адрес возврата после входа или регистрации (?next=…), только на этот же сайт."""
    from django.utils.http import url_has_allowed_host_and_scheme

    nxt = request.POST.get("next") or request.GET.get("next") or ""
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()},
                                               require_https=request.is_secure()):
        return nxt
    return ""


def signup(request):
    nxt = _safe_next(request)
    if request.user.is_authenticated:
        return redirect(nxt or "accounts:cabinet")
    form = SignUpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        messages.success(request, _("Добро пожаловать, %(name)s! Регистрация прошла успешно.") % {"name": user.username})
        return redirect(nxt or "accounts:cabinet")
    return render(request, "accounts/signup.html", {"form": form, "next": nxt})


def _cabinet_stats(user):
    paid = user.orders.filter(status=Order.Status.PAID)
    return {
        "purchased": user.licenses.active().values("product").distinct().count(),
        "spent": list(paid.values("currency").annotate(total=Sum("amount")).order_by("currency")),
        "pending": user.orders.filter(status=Order.Status.PENDING).count(),
    }


@login_required
def cabinet(request):
    """Личный кабинет: библиотека купленных (и доступных по роли) продуктов со скачиванием."""
    user = request.user
    from payments.models import License

    active = License.objects.active().filter(user=user).select_related("bundle")
    library = list(
        Product.objects.filter(pk__in=active.values("product"))
        .annotate(purchased_at=Max("licenses__starts_at"))
        .order_by("-purchased_at")
    )
    # Срок и автопродление для каждого продукта
    keys = {}
    for lic in active.select_related("bundle").prefetch_related("activations").order_by("starts_at"):
        keys.setdefault(lic.product_id, []).append(lic)
    from payments import diskforge

    for p in library:
        p.license = p.license_for(user)
        p.keys = keys.get(p.pk, [])
        for k in p.keys:
            k.dfs = diskforge.cabinet_orders(k) if k.edition_id else []
            k.df_seats = len({df.seat for df in k.dfs})
    expired = [lic for lic in License.objects.filter(user=user, revoked=False, expires_at__lte=timezone.now())
               .exclude(product__in=[p.pk for p in library]).select_related("product").order_by("-expires_at")]
    seen, expired_unique = set(), []
    for lic in expired:
        if lic.product_id not in seen:
            seen.add(lic.product_id)
            expired_unique.append(lic)
    role_products = Product.objects.none()
    if roles.has_free_access(user):
        # Платные продукты и тестовые сборки, которые группа получает без покупки
        role_products = (
            Product.objects.visible_to(user)
            .filter(Q(price__gt=0) | Q(is_published=False))
            .exclude(pk__in=[p.pk for p in library])
            .order_by("is_published", "title")
        )
    # Альфа и бета, на тестирование которых пользователь назначен
    test_products = (
        Product.objects.filter(Q(release_stage=Product.Stage.ALPHA, alpha_testers=user)
                               | Q(release_stage=Product.Stage.BETA, alpha_testers=user)
                               | Q(release_stage=Product.Stage.BETA, beta_testers=user))
        .distinct().order_by("title")
    )
    return render(request, "accounts/cabinet.html", {
        "tab": "library",
        "library": library,
        "expired": expired_unique,
        "role_products": role_products,
        "test_products": test_products,
        "stats": _cabinet_stats(user),
    })


@login_required
def order_history(request):
    orders = request.user.orders.select_related("product")
    status = request.GET.get("status", "")
    if status in Order.Status.values:
        orders = orders.filter(status=status)
    return render(request, "accounts/orders.html", {
        "tab": "orders",
        "page": Paginator(orders, 20).get_page(request.GET.get("page")),
        "status": status,
        "statuses": Order.Status.choices,
        "stats": _cabinet_stats(request.user),
    })


@login_required
def profile(request, avatar_form=None):
    user = request.user
    return render(
        request,
        "accounts/profile.html",
        {
            "tab": "profile",
            "topics": user.topics.select_related("category")[:10],
            "post_count": user.forum_posts.count(),
            "stats": _cabinet_stats(user),
            "avatar_form": avatar_form or AvatarForm(),
        },
    )


@login_required
@require_POST
def avatar_update(request):
    form = AvatarForm(request.POST, request.FILES)
    if not form.is_valid():
        return profile(request, avatar_form=form)
    save_avatar(request.user, form.cleaned_data["avatar"])
    messages.success(request, _("Аватар обновлён."))
    return redirect("accounts:profile")


@login_required
@require_POST
def avatar_remove(request):
    delete_avatar(request.user)
    messages.info(request, _("Аватар удалён."))
    return redirect("accounts:profile")
