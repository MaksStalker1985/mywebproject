from django.contrib.sitemaps import Sitemap
from django.urls import reverse

from catalog.models import Product

from .models import Page


class StaticSitemap(Sitemap):
    i18n = True
    alternates = True
    changefreq = "weekly"

    def items(self):
        return ["core:home", "catalog:list", "catalog:games", "catalog:software", "core:contact", "core:pricing", "news:list"]

    def location(self, item):
        return reverse(item)


class ProductSitemap(Sitemap):
    i18n = True
    alternates = True
    changefreq = "weekly"

    def items(self):
        return Product.objects.filter(is_published=True).order_by("pk")

    def lastmod(self, obj):
        return obj.updated_at


class NewsSitemap(Sitemap):
    i18n = True
    alternates = True
    changefreq = "monthly"
    priority = 0.5

    def items(self):
        from news.models import News

        return News.objects.published().order_by("pk")

    def lastmod(self, obj):
        return obj.published_at


class TopicSitemap(Sitemap):
    """Разделы продуктов под поисковые запросы (/catalog/<продукт>/guides/<раздел>/)."""

    i18n = True
    alternates = True
    changefreq = "monthly"
    priority = 0.6

    def items(self):
        from catalog.models import ProductTopic

        return (ProductTopic.objects.filter(is_published=True, product__is_published=True)
                .select_related("product").order_by("pk"))

    def lastmod(self, obj):
        return obj.updated_at


class BundleSitemap(Sitemap):
    i18n = True
    alternates = True
    changefreq = "monthly"
    priority = 0.5

    def items(self):
        from catalog.models import ProductBundle

        return ProductBundle.objects.filter(is_published=True).order_by("pk")


class PageSitemap(Sitemap):
    i18n = True
    alternates = True
    changefreq = "monthly"
    priority = 0.3

    def items(self):
        return Page.objects.filter(is_published=True).order_by("pk")

    def lastmod(self, obj):
        return obj.updated_at


SITEMAPS = {"static": StaticSitemap, "products": ProductSitemap, "topics": TopicSitemap, "bundles": BundleSitemap, "news": NewsSitemap, "pages": PageSitemap}
