from django.urls import path

from . import diskforge, guest, keys, receipts, views

app_name = "payments"

urlpatterns = [
    path("buy/<slug:slug>/", views.checkout, name="checkout"),
    path("buy/<slug:slug>/guest/", guest.guest_checkout, name="guest_checkout"),
    path("buy/bundle/<slug:slug>/guest/", guest.guest_bundle_checkout, name="guest_bundle_checkout"),
    path("download/<str:token>/", receipts.license_download, name="license_download"),
    path("devices/<int:pk>/remove/", keys.remove_device, name="remove_device"),
    path("licenses/<int:pk>/diskforge/hardware/", diskforge.hardware_code_view, name="diskforge_hardware"),
    path("licenses/<int:pk>/diskforge/<str:kind>/", diskforge.license_file_view, name="diskforge_file"),
    path("promo/<slug:slug>/", views.apply_promo, name="apply_promo"),
    path("invoice/<slug:slug>/", views.invoice_request, name="invoice_request"),
    path("buy/bundle/<slug:slug>/", views.bundle_checkout, name="bundle_checkout"),
    path("invoice/bundle/<slug:slug>/", views.bundle_invoice, name="bundle_invoice"),
    path("licenses/<int:pk>/cancel/", views.cancel_subscription, name="cancel_subscription"),
    path("orders/<int:pk>/invoice/", views.invoice_detail, name="invoice"),
    path("orders/<int:pk>/invoice/cancel/", views.invoice_cancel, name="invoice_cancel"),
    path("orders/", views.order_list, name="orders"),
    path("orders/<int:pk>/", views.result, name="result"),
    path("orders/<int:pk>/demo/", views.demo_checkout, name="demo_checkout"),
    path("orders/<int:pk>/paddle/", views.paddle_checkout, name="paddle_checkout"),
]
