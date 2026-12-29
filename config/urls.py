from django.conf import settings
from django.conf.urls.i18n import i18n_patterns
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.sitemaps.views import sitemap
from django.templatetags.static import static as static_url
from django.http import HttpResponsePermanentRedirect
from django.urls import include, path

from catalog import views as catalog_views
from core import views as core_views
from core.language import set_language
from core.sitemaps import SITEMAPS
from payments import keys as license_keys
from payments import views as payments_views

urlpatterns = [
    # Переключение языка (POST с полем language)
    path("i18n/setlang/", set_language, name="set_language"),
    path("robots.txt", core_views.robots_txt, name="robots_txt"),
    path("llms.txt", core_views.llms_txt, name="llms_txt"),
    *[path(f"{short}/", core_views.legal_shortcut, {"shortcut": short}) for short in core_views.LEGAL_SHORTCUTS],
    *[path(short, core_views.legal_shortcut, {"shortcut": short}) for short in core_views.LEGAL_SHORTCUTS],
    path("sitemap.xml", sitemap, {"sitemaps": SITEMAPS}, name="django.contrib.sitemaps.views.sitemap"),
    # Адрес считается при запросе: с хешированными именами статики манифест есть только после collectstatic
    path("favicon.ico", lambda request: HttpResponsePermanentRedirect(static_url("img/favicon.png"))),
    # Уведомления от Stripe — без языкового префикса
    path("payments/webhook/stripe/", payments_views.stripe_webhook, name="stripe_webhook"),
    path("payments/webhook/paddle/", payments_views.paddle_webhook, name="paddle_webhook"),
    # API ключей лицензий для программ (без языкового префикса)
    path("api/licenses/activate/", license_keys.activate, name="license_activate"),
    path("api/licenses/check/", license_keys.check, name="license_check"),
    path("api/licenses/deactivate/", license_keys.deactivate, name="license_deactivate"),
    # API программы администратора (Windows); вход по токену устройства
    path("api/admin/v1/", include("adminapi.urls")),
    # Укажите этот адрес в Paddle → Checkout settings → Default payment link
    path("payments/paddle/pay/", payments_views.paddle_payment_link, name="paddle_payment_link"),
    # Онлайн-обновления: программа проверяет манифест по постоянному адресу без языкового префикса
    path("downloads/<slug:slug>/updates.json", catalog_views.update_manifest, name="update_manifest"),
    path("downloads/<slug:slug>/<str:filename>", catalog_views.release_file, name="release_file"),
]

# Все страницы сайта получают префикс языка: /ru/, /en/, /uk/
urlpatterns += i18n_patterns(
    path("admin/", admin.site.urls),
    path("", include("core.urls")),
    path("catalog/", include("catalog.urls")),
    path("forum/", include("forum.urls")),
    path("news/", include("news.urls")),
    path("accounts/", include("accounts.urls")),
    path("payments/", include("payments.urls")),
    path("manage/", include("dashboard.urls")),
)

if settings.DEBUG:
    # Публичны только обложки и аватары; установочные файлы (downloads/) выдаются после проверки покупки
    for public_dir in ("covers", "avatars"):
        urlpatterns += static(f"{settings.MEDIA_URL}{public_dir}/", document_root=settings.MEDIA_ROOT / public_dir)
