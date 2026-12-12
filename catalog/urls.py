from django.urls import path

from . import reviews, views
from .models import Product

app_name = "catalog"

urlpatterns = [
    path("", views.product_list, name="list"),
    path("games/", views.product_list, {"kind": Product.Kind.GAME}, name="games"),
    path("software/", views.product_list, {"kind": Product.Kind.SOFTWARE}, name="software"),
    path("bundles/<slug:slug>/", views.bundle_detail, name="bundle"),
    path("<slug:slug>/", views.product_detail, name="detail"),
    path("<slug:slug>/guides/<slug:topic>/", views.topic_detail, name="topic"),
    path("<slug:slug>/review/", reviews.review_submit, name="review"),
    path("<slug:slug>/review/delete/", reviews.review_delete, name="review_delete"),
    path("<slug:slug>/download/", views.product_download, name="download"),
    path("<slug:slug>/download/<str:os_name>/", views.product_download, name="download_os"),
    path("<slug:slug>/demo/", views.demo_download, name="demo"),
    path("<slug:slug>/demo/<str:os_name>/", views.demo_download, name="demo_os"),
]
