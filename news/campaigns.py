"""Отправка писем подписчикам (Панель → Новости и рассылка → Письма подписчикам).

Письмо уходит каждому подтверждённому подписчику на его языке, с кнопкой-ссылкой (с UTM-метками,
чтобы покупки из рассылки были видны в Панели → Продвижение) и ссылкой для отписки.
Отправка идёт порциями: кому письмо уже ушло, записано в Delivery — повторный запуск продолжает
с того же места и никому не шлёт дважды.
"""
import logging
from urllib.parse import urlencode

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.html import escape
from django.utils.translation import gettext as _

from .models import Delivery, Subscriber

log = logging.getLogger(__name__)
BATCH = 200


def recipients(campaign):
    done = Delivery.objects.filter(campaign=campaign).values("email")
    return Subscriber.objects.filter(confirmed=True).exclude(email__in=done).order_by("pk")


def button_link(campaign, lang, base_url):
    url = (campaign.button_url or "").strip()
    if not url:
        return ""
    if url.startswith("/"):
        if not url.startswith(("/ru/", "/en/", "/uk/")):
            url = f"/{lang}{url}"
        url = base_url.rstrip("/") + url
    tags = urlencode({"utm_source": "newsletter", "utm_medium": "email", "utm_campaign": campaign.slug})
    return url + ("&" if "?" in url else "?") + tags


def build(campaign, lang, base_url, unsubscribe_token=None, to=None):
    """Письмо на языке lang. Без unsubscribe_token — для предпросмотра и тестовой отправки."""
    lang = lang if lang in ("en", "uk") else "ru"
    with translation.override(lang):
        subject = campaign.text("subject", lang)
        body = campaign.text("body", lang).strip()
        button = campaign.text("button_text", lang).strip()
        link = button_link(campaign, lang, base_url)
        if unsubscribe_token:
            unsubscribe = base_url.rstrip("/") + reverse("news:unsubscribe", args=[unsubscribe_token])
        else:
            unsubscribe = base_url.rstrip("/") + reverse("core:home") + "#"
        footer = _("Вы получили это письмо, потому что подписались на новости TechVault.")
        unsub_text = _("Отписаться")

    text = body
    if link:
        text += f"\n\n{button or link}: {link}"
    text += f"\n\n—\n{footer}\n{unsub_text}: {unsubscribe}\n"

    paragraphs = "".join(
        f'<p style="margin:0 0 14px;line-height:1.55">{escape(p).replace(chr(10), "<br>")}</p>'
        for p in body.split("\n\n") if p.strip())
    cta = ""
    if link:
        cta = (f'<p style="margin:22px 0"><a href="{escape(link)}" style="background:#1f6feb;color:#fff;'
               f'padding:12px 22px;border-radius:8px;text-decoration:none;font-weight:600;display:inline-block">'
               f'{escape(button or link)}</a></p>')
    html = (f'<div style="font-family:Segoe UI,Arial,sans-serif;font-size:15px;color:#1b2430;max-width:600px;'
            f'margin:0 auto;padding:24px"><p style="font-size:20px;font-weight:700;margin:0 0 18px;color:#0b1b33">'
            f'TechVault</p>{paragraphs}{cta}<hr style="border:none;border-top:1px solid #dde3ea;margin:28px 0 12px">'
            f'<p style="font-size:12px;color:#6b7785;margin:0">{escape(footer)} '
            f'<a href="{escape(unsubscribe)}" style="color:#6b7785">{escape(unsub_text)}</a></p></div>')

    msg = EmailMultiAlternatives(subject, text, settings.DEFAULT_FROM_EMAIL, [to] if to else [])
    msg.attach_alternative(html, "text/html")
    if unsubscribe_token:
        msg.extra_headers["List-Unsubscribe"] = f"<{unsubscribe}>"
    return msg, html


def send_batch(campaign, base_url, limit=BATCH):
    """Отправляет следующую порцию. Возвращает (отправлено, ошибок, осталось)."""
    batch = list(recipients(campaign)[:limit])
    sent = failed = 0
    connection = get_connection()
    try:
        connection.open()
        for sub in batch:
            msg, _html = build(campaign, sub.language, base_url, sub.token, to=sub.email)
            msg.connection = connection
            error = ""
            try:
                msg.send()
                sent += 1
            except Exception as exc:  # одна плохая почта не останавливает рассылку
                log.exception("Письмо «%s» не ушло на %s", campaign, sub.email)
                error = str(exc)[:300]
                failed += 1
            Delivery.objects.get_or_create(campaign=campaign, email=sub.email, defaults={"error": error})
    finally:
        connection.close()
    remaining = recipients(campaign).count()
    if not remaining and not campaign.sent_at:
        campaign.sent_at = timezone.now()
        campaign.save(update_fields=["sent_at"])
    return sent, failed, remaining
