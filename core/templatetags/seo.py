"""Теги для поисковиков: ссылки на ту же страницу на других языках (hreflang)."""
from django import template
from django.conf import settings
from django.urls import translate_url
from django.utils.html import format_html, format_html_join

register = template.Library()


@register.simple_tag(takes_context=True)
def hreflang_links(context):
    request = context.get("request")
    if request is None:
        return ""
    base = f"{request.scheme}://{request.get_host()}"
    current = request.path
    links = []
    for code, _name in settings.LANGUAGES:
        url = translate_url(current, code)
        if url == current and not current.startswith(f"/{code}/"):
            return ""  # страница без языковой версии
        links.append((code, base + url))
    links.append(("x-default", base + translate_url(current, settings.FALLBACK_LANGUAGE)))
    return format_html_join("\n  ", '<link rel="alternate" hreflang="{}" href="{}">', links)
