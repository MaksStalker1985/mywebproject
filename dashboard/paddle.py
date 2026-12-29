"""Панель → Заказы → Способы оплаты → Paddle: ключи, проверка, уведомления и выбор режима.

Только для суперпользователя: с этими ключами можно возвращать деньги и отменять подписки."""
import logging

from django.contrib import messages
from django.contrib.auth.mixins import UserPassesTestMixin
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.generic import View

from payments import paddle
from payments.forms import PaddleKeysForm
from payments.models import PaddleKeys, PaymentSettings
from payments.providers import paddle_config_problems

log = logging.getLogger(__name__)


def _title(mode):
    return _("Песочница") if mode == paddle.SANDBOX else _("Боевой режим")


@method_decorator([never_cache, sensitive_post_parameters()], name="dispatch")
class PaddleSettingsView(UserPassesTestMixin, View):
    def test_func(self):
        return self.request.user.is_superuser

    def get(self, request):
        return self._page(request)

    def _page(self, request, bound=None, status=200):
        active = PaymentSettings.load().paddle_mode
        blocks = []
        for mode in paddle.MODES:
            keys = self._keys(mode)
            blocks.append({
                "mode": mode, "title": _title(mode), "keys": keys, "active": mode == active,
                "form": bound if bound is not None and bound.mode == mode else PaddleKeysForm(mode=mode, keys=keys),
                "problems": paddle_config_problems(paddle.panel_config(mode)),
                "unreadable": bool(keys.api_key_enc and not keys.api_key),
            })
        return TemplateResponse(request, "dashboard/paddle_settings.html", {
            "blocks": blocks, "active": active, "active_title": _title(active) if active else "",
            "file_keys": bool(paddle.file_config().api_key),
            "payment_link": paddle.payment_link_url(), "webhook": paddle.webhook_url(),
        }, status=status)

    @staticmethod
    def _keys(mode):
        return PaddleKeys.objects.filter(mode=mode).first() or PaddleKeys(mode=mode)

    def post(self, request):
        action, mode = request.POST.get("action", ""), request.POST.get("mode", "")
        handler = {"save": self._save, "check": self._check, "webhook": self._webhook, "enable": self._enable,
                   "disable": self._disable, "delete": self._delete}.get(action)
        if handler is None or mode not in paddle.MODES:
            return HttpResponseBadRequest("bad action")
        return handler(request, mode) or redirect("dashboard:paddle_settings")

    @sensitive_variables()
    def _save(self, request, mode):
        keys = self._keys(mode)
        form = PaddleKeysForm(request.POST, mode=mode, keys=keys)
        if not form.is_valid():
            return self._page(request, form, status=400)
        changed = [name for name, value in form.cleaned_data.items() if value]
        if not changed:
            messages.info(request, _("Ничего не изменено."))
            return None
        if "api_key" in changed:
            # Неверный ключ не сохраняем: он мог бы заменить рабочий и остановить оплату
            try:
                paddle.verify_key(paddle.PaddleConfig(form.cleaned_data["api_key"], sandbox=mode == paddle.SANDBOX))
            except paddle.PaddleSetupError as exc:
                if exc.rejected:
                    form.add_error("api_key", str(exc))
                    return self._page(request, form, status=400)
                messages.warning(request, _("Ключ сохранён, но не проверен. %(reason)s") % {"reason": exc})
        for name in changed:
            setattr(keys, name, form.cleaned_data[name])
        self._store(request, keys)
        log.info("Ключи Paddle (%s) изменены пользователем %s: %s", mode, request.user.pk, ", ".join(changed))
        messages.success(request, _("%(mode)s: ключи сохранены.") % {"mode": _title(mode)})
        return None

    @staticmethod
    def _store(request, keys):
        keys.updated_by = request.user
        keys.save()

    def _check(self, request, mode):
        config = paddle.panel_config(mode)
        notes = paddle_config_problems(config)
        if config.api_key:
            try:
                notes += paddle.check(config)
            except paddle.PaddleSetupError as exc:
                notes.append(str(exc))
        for note in notes:
            messages.warning(request, note)
        if not notes:
            messages.success(request, _("%(mode)s: ключи действуют, уведомления подключены.") % {"mode": _title(mode)})

    def _webhook(self, request, mode):
        config = paddle.panel_config(mode)
        if not config.api_key:
            messages.error(request, _("Сначала сохраните API-ключ."))
            return
        try:
            secret = paddle.connect_webhook(config)
        except paddle.PaddleSetupError as exc:
            messages.error(request, str(exc))
            return
        keys = self._keys(mode)
        keys.webhook_secret = secret
        self._store(request, keys)
        log.info("Уведомления Paddle (%s) подключены пользователем %s", mode, request.user.pk)
        messages.success(request, _("Уведомления подключены, секрет сохранён."))

    def _enable(self, request, mode):
        problems = paddle_config_problems(paddle.panel_config(mode))
        if problems:
            for problem in problems:
                messages.error(request, problem)
            return
        self._set_mode(request, mode, card_enabled=True)
        if mode == paddle.SANDBOX:
            messages.success(request, _("Песочница включена. Тестовую оплату картой видят только администраторы."))
        else:
            messages.success(request, _("Боевой режим включён: покупатели платят картой настоящими деньгами."))

    def _disable(self, request, mode):
        if PaymentSettings.load().paddle_mode != mode:
            return
        self._set_mode(request, "")
        if paddle.file_config().api_key:
            messages.warning(request, _("Ключи из Панели отключены. Теперь действуют настройки из файла на сервере."))
        else:
            messages.success(request, _("Paddle отключён."))

    @staticmethod
    def _set_mode(request, mode, **extra):
        obj = PaymentSettings.load()
        obj.paddle_mode = mode
        for name, value in extra.items():
            setattr(obj, name, value)
        obj.save()
        log.info("Режим Paddle: %s (пользователь %s)", mode or "выключен", request.user.pk)

    def _delete(self, request, mode):
        if PaymentSettings.load().paddle_mode == mode:
            messages.error(request, _("Этот режим сейчас работает — сначала отключите его."))
            return
        PaddleKeys.objects.filter(mode=mode).delete()
        log.info("Ключи Paddle (%s) удалены пользователем %s", mode, request.user.pk)
        messages.success(request, _("%(mode)s: ключи удалены с сайта. В кабинете Paddle они продолжают действовать — "
                                    "отзовите их там, если больше не нужны.") % {"mode": _title(mode)})
