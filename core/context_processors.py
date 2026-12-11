from django.conf import settings
from django.utils.functional import SimpleLazyObject

from .models import Page

# Страницы, на которые ведут пункты меню и быстрые ссылки (создаются в Панели → Страницы)
NAV_PAGE_SLUGS = ("docs", "roadmap")


def _sale_banner():
    """Идущая распродажа с баннером (с ближайшим окончанием) или None."""
    from django.utils import timezone

    from payments.models import Sale

    now = timezone.now()
    sale = (Sale.objects.filter(is_active=True, show_banner=True, starts_at__lte=now, ends_at__gt=now)
            .prefetch_related("products").order_by("ends_at").first())
    return sale or False


def _marketing(request):
    """Настройки продвижения; счётчик не включается для сотрудников и в Панели — не портит статистику."""
    from .models import MarketingSettings

    s = MarketingSettings.load()
    user = getattr(request, "user", None)
    s.track = s.is_ready and not (user is not None and user.is_staff) and "/manage/" not in request.path
    return s


def _festive(request):
    from .festive import current_effect
    from .models import HomeSettings

    return current_effect(HomeSettings.load(), request) or False


def _press_kit_on():
    from .models import PressKitSettings

    return PressKitSettings.load().enabled


def site(request):
    """Ссылки на информационные страницы в подвале, документацию и план развития в меню,
    контакт поддержки."""
    return {
        "footer_pages": Page.objects.filter(is_published=True, show_in_footer=True).only(
            "slug", "title_ru", "title_en", "title_uk"),
        "nav_pages": SimpleLazyObject(lambda: {
            p.slug: p for p in Page.objects.filter(is_published=True, slug__in=NAV_PAGE_SLUGS)}),
        "support_email": settings.CONTACT_EMAIL,
        "sale_banner": SimpleLazyObject(_sale_banner),
        "festive": SimpleLazyObject(lambda: _festive(request)),
        "marketing": SimpleLazyObject(lambda: _marketing(request)),
        "press_kit_on": SimpleLazyObject(_press_kit_on),
    }
