"""Язык сайта и писем, если посетитель его не выбрал: settings.FALLBACK_LANGUAGE (английский).

LANGUAGE_CODE остаётся русским: на нём написаны исходные строки, и он нужен переводам Django.
"""
from django.conf import settings
from django.middleware.locale import LocaleMiddleware
from django.utils import translation
from django.utils.translation.trans_real import parse_accept_lang_header
from django.views import i18n


def is_chosen(request):
    """Язык известен: из адреса (/ru/…), переключателя на сайте или настроек браузера."""
    languages = dict(settings.LANGUAGES)
    if translation.get_language_from_path(request.path_info):
        return True
    if request.COOKIES.get(settings.LANGUAGE_COOKIE_NAME) in languages:
        return True
    accepted = parse_accept_lang_header(request.META.get("HTTP_ACCEPT_LANGUAGE", ""))
    return any(code.split("-")[0] in languages for code, _weight in accepted)


class LanguageMiddleware(LocaleMiddleware):
    def process_request(self, request):
        super().process_request(request)
        if not is_chosen(request):
            translation.activate(settings.FALLBACK_LANGUAGE)
            request.LANGUAGE_CODE = translation.get_language()


def set_language(request):
    """Переключатель языка. Django ищет страницу next в языке самого запроса, а у него нет префикса: с английским
    браузером переход с /ru/… на украинский оставлял на русской странице. Поэтому берём язык из next."""
    current = translation.get_language_from_path(request.POST.get("next", ""))
    if current:
        translation.activate(current)
    return i18n.set_language(request)


def email_language(code):
    """Язык письма покупателю по сохранённому языку заказа."""
    return code if code in dict(settings.LANGUAGES) else settings.FALLBACK_LANGUAGE
