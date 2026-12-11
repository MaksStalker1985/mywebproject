"""Праздничное оформление: какой эффект показывать сегодня.

«Автоматически» выбирает по календарю: Рождество и Новый год (15 декабря — 14 января),
День святого Валентина (10–14 февраля), Пасха (неделя до и после — и православной, и католической),
Хэллоуин (25–31 октября). Вне этих дат эффекта нет.
"""
import datetime

from django.utils import timezone

EFFECTS = ("christmas", "easter", "valentine", "halloween", "autumn", "confetti")


def western_easter(year):
    """Католическая и протестантская Пасха (григорианский календарь), алгоритм Гаусса/Мееуса."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return datetime.date(year, month, day + 1)


def orthodox_easter(year):
    """Православная Пасха: юлианский расчёт, переведённый в григорианскую дату (1900–2099: +13 дней)."""
    a, b, c = year % 4, year % 7, year % 19
    d = (19 * c + 15) % 30
    e = (2 * a + 4 * b - d + 34) % 7
    month, day = divmod(d + e + 114, 31)
    return datetime.date(year, month, day + 1) + datetime.timedelta(days=13)


def calendar_effect(day):
    if (day.month == 12 and day.day >= 15) or (day.month == 1 and day.day <= 14):
        return "christmas"
    if day.month == 2 and 10 <= day.day <= 14:
        return "valentine"
    if day.month == 10 and day.day >= 25:
        return "halloween"
    week = datetime.timedelta(days=7)
    for easter in (western_easter(day.year), orthodox_easter(day.year)):
        if easter - week <= day <= easter + week:
            return "easter"
    return ""


def current_effect(settings_obj, request=None, today=None):
    """{"name": …, "intensity": …} или None."""
    s = settings_obj
    effect = s.festive_effect
    if effect == "off":
        return None
    today = today or timezone.localdate()
    if s.festive_start and today < s.festive_start:
        return None
    if s.festive_end and today > s.festive_end:
        return None
    if effect == "auto":
        effect = calendar_effect(today)
    if effect not in EFFECTS:
        return None
    if s.festive_scope == "home" and request is not None:
        match = getattr(request, "resolver_match", None)
        if not match or match.view_name != "core:home":
            return None
    return {"name": effect, "intensity": s.festive_intensity}
