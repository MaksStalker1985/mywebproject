from django.urls import path

from . import views

app_name = "adminapi"

urlpatterns = [
    path("login/", views.login, name="login"),
    path("logout/", views.logout, name="logout"),
    path("me/", views.me, name="me"),
    path("overview/", views.overview, name="overview"),
    path("orders/", views.orders, name="orders"),
    path("orders/<int:pk>/status/", views.order_status, name="order_status"),
    path("orders/<int:pk>/refund/", views.order_refund, name="order_refund"),
    path("orders/<int:pk>/invoice/", views.order_invoice, name="order_invoice"),
    path("licenses/", views.licenses, name="licenses"),
    path("licenses/<int:pk>/", views.license_action, name="license_action"),
    path("diskforge/", views.diskforge_orders, name="diskforge_orders"),
    path("diskforge/<int:pk>/", views.diskforge_edit, name="diskforge_edit"),
    path("diskforge/<int:pk>/issue/", views.diskforge_issue, name="diskforge_issue"),
    path("messages/", views.contact_messages, name="messages"),
    path("messages/<int:pk>/", views.contact_message_update, name="message_update"),
]
