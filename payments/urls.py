from django.urls import path

from . import guest, views

app_name = "payments"

urlpatterns = [
    path("buy/<slug:slug>/", views.checkout, name="checkout"),
    path("buy/<slug:slug>/guest/", guest.guest_checkout, name="guest_checkout"),
    path("promo/<slug:slug>/", views.apply_promo, name="apply_promo"),
    path("invoice/<slug:slug>/", views.invoice_request, name="invoice_request"),
    path("orders/<int:pk>/invoice/", views.invoice_detail, name="invoice"),
    path("orders/<int:pk>/invoice/cancel/", views.invoice_cancel, name="invoice_cancel"),
    path("orders/", views.order_list, name="orders"),
    path("orders/<int:pk>/", views.result, name="result"),
    path("orders/<int:pk>/demo/", views.demo_checkout, name="demo_checkout"),
    path("orders/<int:pk>/paddle/", views.paddle_checkout, name="paddle_checkout"),
]
