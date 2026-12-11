from django.conf import settings
from django.utils.functional import SimpleLazyObject

from .models import Page

# Страницы, на которые ведут пункты меню и быстрые ссылки (создаются в Панели → Страницы)
NAV_PAGE_SLUGS = ("docs", "roadmap")


def site(request):
    """Ссылки на информационные страницы в подвале, документацию и план развития в меню,
    контакт поддержки."""
    return {
        "footer_pages": Page.objects.filter(is_published=True, show_in_footer=True).only(
            "slug", "title_ru", "title_en", "title_uk"),
        "nav_pages": SimpleLazyObject(lambda: {
            p.slug: p for p in Page.objects.filter(is_published=True, slug__in=NAV_PAGE_SLUGS)}),
        "support_email": settings.CONTACT_EMAIL,
    }
