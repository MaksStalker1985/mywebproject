import logging

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from core import attribution
from core.utils import client_ip

from .models import News, Subscriber

log = logging.getLogger(__name__)

SUBSCRIBE_LIMIT_PER_IP = 10
SUBSCRIBE_WINDOW = 3600


def news_list(request):
    items = News.objects.published().select_related("product")
    tag = request.GET.get("tag", "")
    if tag in News.Tag.values:
        items = items.filter(tag=tag)
    page = Paginator(items, 12).get_page(request.GET.get("page"))
    return render(request, "news/list.html", {"page_obj": page, "tag": tag, "tags": News.Tag.choices,
                                              # Фильтр по типу и страницы 2+ — не в индекс
                                              "noindex": bool(tag) or page.number > 1})


def news_detail(request, slug):
    item = get_object_or_404(News.objects.published().select_related("product"), slug=slug)
    more = News.objects.published().exclude(pk=item.pk)[:3]
    # Выпуск обновления: снимки экрана продукта прямо в новости
    shots = list(item.product.images.all()[:4]) if item.product and item.tag == News.Tag.UPDATE else []
    return render(request, "news/detail.html", {"item": item, "more": more, "shots": shots})


class SubscribeForm(forms.Form):
    email = forms.EmailField(max_length=254)


def _back(request):
    nxt = request.POST.get("next") or request.META.get("HTTP_REFERER") or ""
    if nxt and url_has_allowed_host_and_scheme(nxt, {request.get_host()}, request.is_secure()):
        return redirect(nxt)
    return redirect("core:home")


@require_POST
def subscribe(request):
    """Подписка с подтверждением по ссылке. Ответ одинаковый, есть адрес в базе или нет."""
    form = SubscribeForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("Укажите корректный e-mail."))
        return _back(request)
    key = f"subscribe:ip:{client_ip(request)}"
    cache.add(key, 0, SUBSCRIBE_WINDOW)
    try:
        count = cache.incr(key)
    except ValueError:
        cache.set(key, 1, SUBSCRIBE_WINDOW)
        count = 1
    if count > SUBSCRIBE_LIMIT_PER_IP:
        messages.error(request, _("Слишком много попыток. Попробуйте через час."))
        return _back(request)

    email = form.cleaned_data["email"].strip().lower()
    sub, created = Subscriber.objects.get_or_create(email=email, defaults={
        "language": (get_language() or "ru")[:2], "source": attribution.current(request).get("source", "")})
    if not sub.confirmed:
        link = request.build_absolute_uri(reverse("news:confirm", args=[sub.token]))
        unsubscribe = request.build_absolute_uri(reverse("news:unsubscribe", args=[sub.token]))
        body = _(
            "Здравствуйте!\n\nПодтвердите подписку на новости TechVault — обновления программ, "
            "дневники разработки и специальные предложения:\n%(link)s\n\n"
            "Если вы не подписывались, просто проигнорируйте это письмо — без подтверждения писем не будет.\n"
            "Отписаться: %(unsubscribe)s\n\n— TechVault"
        ) % {"link": link, "unsubscribe": unsubscribe}
        try:
            send_mail(_("Подтвердите подписку на TechVault"), body, settings.DEFAULT_FROM_EMAIL, [email])
        except Exception:
            log.exception("Не удалось отправить письмо подтверждения подписки")
    messages.success(request, _("Проверьте почту: мы отправили письмо для подтверждения подписки."))
    return _back(request)


def confirm(request, token):
    sub = get_object_or_404(Subscriber, token=token)
    if not sub.confirmed:
        sub.confirmed = True
        sub.confirmed_at = timezone.now()
        sub.save(update_fields=["confirmed", "confirmed_at"])
    messages.success(request, _("Подписка подтверждена. Спасибо!"))
    return redirect("news:list")


def unsubscribe(request, token):
    """GET — страница с кнопкой (почтовые сканеры открывают ссылки сами), POST — отписка."""
    sub = Subscriber.objects.filter(token=token).first()
    if request.method == "POST":
        if sub is not None:
            sub.delete()
        messages.success(request, _("Вы отписались от рассылки."))
        return redirect("core:home")
    return render(request, "news/unsubscribe.html", {"sub": sub})
