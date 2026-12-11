from django.urls import path

from . import views

app_name = "core"

urlpatterns = [
    path("", views.home, name="home"),
    path("contact/", views.contact, name="contact"),
    path("pricing/", views.pricing, name="pricing"),
    path("press/", views.press, name="press"),
    path("press/<slug:slug>.zip", views.press_pack, name="press_pack"),
    path("p/<slug:slug>/", views.page, name="page"),
]
