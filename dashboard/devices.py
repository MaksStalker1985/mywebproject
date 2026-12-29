"""Панель → Программа администратора: устройства, на которых выполнен вход, их отключение и журнал действий.

Сотрудник видит и отключает свои устройства, суперпользователь — все."""
from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views import View

from adminapi.models import IDLE_DAYS, AdminDevice, AdminLog
from core.utils import client_ip

from .views import StaffRequiredMixin


def _visible(qs, user):
    return qs if user.is_superuser else qs.filter(user=user)


class DeviceListView(StaffRequiredMixin, View):
    def get(self, request):
        devices = _visible(AdminDevice.objects.select_related("user"), request.user).filter(revoked_at__isnull=True)
        log = _visible(AdminLog.objects.all(), request.user)
        return render(request, "dashboard/devices.html", {
            "devices": devices, "idle_days": IDLE_DAYS,
            "page_obj": Paginator(log, 50).get_page(request.GET.get("page"))})

    def post(self, request):
        device = get_object_or_404(_visible(AdminDevice.objects.all(), request.user), pk=request.POST.get("device"))
        if device.revoke():
            AdminLog.objects.create(action=AdminLog.Action.DEVICE_REVOKED, user=request.user,
                                    username=request.user.get_username()[:150], target=device.name,
                                    ip=client_ip(request)[:45])
            messages.success(request, _("Устройство «%(name)s» отключено: программа попросит войти заново.")
                             % {"name": device.name})
        return redirect("dashboard:devices")
