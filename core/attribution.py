"""Откуда пришёл посетитель: UTM-метки ссылки (?utm_source=…) или сайт, с которого он перешёл.

Запоминается в сессии и записывается в заказ и подписку — в Панели → Продвижение видно, какие
каналы приносят продажи. Сторонние трекеры и cookie для рекламы не используются; сессия
создаётся только у тех, кто пришёл по ссылке с меткой или с другого сайта.
"""
from urllib.parse import urlsplit

SESSION_KEY = "attribution"
SKIP_PREFIXES = ("/static/", "/media/", "/downloads/", "/payments/webhook/")
FIELD = 100


def _clean(value):
    return (value or "").strip()[:FIELD]


def capture(request):
    if request.method != "GET" or request.path.startswith(SKIP_PREFIXES) or "/manage/" in request.path:
        return
    get = request.GET
    if get.get("utm_source") or get.get("ref"):
        data = {"source": _clean(get.get("utm_source") or get.get("ref")), "medium": _clean(get.get("utm_medium")),
                "campaign": _clean(get.get("utm_campaign"))}
        if request.session.get(SESSION_KEY) != data:
            request.session[SESSION_KEY] = data
        return
    referer = request.META.get("HTTP_REFERER", "")
    if not referer or SESSION_KEY in request.session:
        return
    host = (urlsplit(referer).hostname or "").lower()
    own = request.get_host().split(":")[0].lower()
    if host and host != own and not host.endswith("." + own):
        host = host[4:] if host.startswith("www.") else host
        request.session[SESSION_KEY] = {"source": _clean(host), "medium": "referral", "campaign": ""}


class AttributionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        capture(request)
        return self.get_response(request)


def current(request):
    return request.session.get(SESSION_KEY) or {} if hasattr(request, "session") else {}


def order_fields(request):
    data = current(request)
    return {"utm_source": data.get("source", ""), "utm_medium": data.get("medium", ""),
            "utm_campaign": data.get("campaign", "")}
