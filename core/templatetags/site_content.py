from django import template

from core import site_content

register = template.Library()


@register.simple_tag(takes_context=True)
def site_text(context, key, default=None):
    """Текст, который администратор может заменить (core/site_content.py)."""
    return site_content.text(key, default, context.get("request"))


@register.simple_tag(takes_context=True)
def site_image(context, key):
    return site_content.image_url(key, context.get("request"))
