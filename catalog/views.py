import re
from urllib.parse import quote

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import F, Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import content_disposition_header, http_date
from django.utils.translation import gettext as _

from core.utils import client_ip

from payments.models import InvoiceSettings
from payments.providers import card_checkout_available

from .models import Product


def product_list(request, kind=None):
    products = Product.objects.filter(is_published=True).prefetch_related("builds")
    if kind:
        products = products.filter(kind=kind)

    query = request.GET.get("q", "").strip()
    if query:
        products = products.filter(
            Q(title__icontains=query) | Q(short_description__icontains=query) | Q(genre__icontains=query)
        )

    platform = request.GET.get("platform", "")
    if platform in Product.Platform.values:
        products = products.filter(platform=platform)

    stage = request.GET.get("stage", "")
    if stage in Product.Stage.values:
        products = products.filter(release_stage=stage)

    sort = request.GET.get("sort", "new")
    products = products.order_by("-download_count" if sort == "popular" else "-created_at")

    page = Paginator(products, 9).get_page(request.GET.get("page"))
    return render(
        request,
        "catalog/list.html",
        {
            "page": page,
            "kind": kind,
            "query": query,
            "platform": platform,
            "sort": sort,
            "platforms": Product.Platform.choices,
            "stage": stage,
            "stages": Product.Stage.choices,
            "kinds": Product.Kind,
        },
    )


def product_detail(request, slug):
    product = get_object_or_404(Product.objects.prefetch_related("builds"), slug=slug)
    if not product.is_visible_to(request.user):
        raise Http404
    related = Product.objects.filter(is_published=True, kind=product.kind).exclude(pk=product.pk)[:3]
    return render(
        request,
        "catalog/detail.html",
        {
            "product": product,
            "related": related,
            "has_access": product.is_available_to(request.user),
            "owned": product.is_owned_by(request.user),
            "purchased": product.is_purchased_by(request.user),
            "visitor_os": visitor_os(request),
            "invoices_enabled": not product.is_free and InvoiceSettings.accepting(),
            "card_enabled": not product.is_free and card_checkout_available(),
        },
    )


DOWNLOAD_COUNT_WINDOW = 24 * 60 * 60


def _count_download(request, product, field="download_count"):
    """Увеличивает счётчик скачиваний только для настоящего нового скачивания:
    не для HEAD-запросов, не для докачки (Range с ненулевого байта) и не чаще раза в сутки
    для одного пользователя (или IP, если не вошёл) и продукта."""
    if request.method != "GET":
        return
    byte_range = request.headers.get("Range", "")
    if byte_range and not byte_range.replace(" ", "").startswith("bytes=0-"):
        return
    who = f"u{request.user.pk}" if request.user.is_authenticated else f"ip{client_ip(request)}"
    if cache.add(f"dl:{field}:{product.pk}:{who}", 1, DOWNLOAD_COUNT_WINDOW):
        Product.objects.filter(pk=product.pk).update(**{field: F(field) + 1})


def visitor_os(request):
    """ОС посетителя по User-Agent: windows / macos / linux или None (телефоны и неизвестные)."""
    ua = request.headers.get("User-Agent", "")
    if "Android" in ua or "iPhone" in ua or "iPad" in ua:
        return None
    if "Windows" in ua:
        return "windows"
    if "Macintosh" in ua or "Mac OS X" in ua:
        return "macos"
    if "Linux" in ua or "X11" in ua:
        return "linux"
    return None


def product_download(request, slug, os_name=None):
    """Скачивание основного файла или сборки для конкретной ОС (/download/windows/ и т.п.).
    Без указания ОС у продукта только со сборками под ОС отдаётся сборка под систему посетителя."""
    product = get_object_or_404(Product, slug=slug)
    if not product.is_visible_to(request.user):
        raise Http404
    if os_name is not None:
        build = product.build_for(os_name)
        if build is None:
            raise Http404
        fieldfile = build.file
    elif product.file:
        fieldfile = product.file
    elif product.os_builds:
        build = product.build_for(visitor_os(request))
        if build is None and len(product.os_builds) == 1:
            build = product.os_builds[0]
        if build is None:
            if product.is_available_to(request.user):
                messages.info(request, _("Выберите версию для вашей операционной системы."))
            return redirect(product.get_absolute_url() + "#downloads")
        fieldfile = build.file
    else:
        raise Http404
    if not product.is_available_to(request.user):
        messages.info(request, _("Этот продукт платный. Купите его, чтобы скачать."))
        return redirect(product)
    return _serve_file(request, product, fieldfile)


def demo_download(request, slug, os_name=None):
    """Демо-версия: бесплатно для всех, кто видит продукт. Без ОС — файл под систему посетителя
    или общий демо-файл."""
    product = get_object_or_404(Product, slug=slug)
    if not product.is_visible_to(request.user):
        raise Http404
    if os_name is not None:
        build = product.demo_for(os_name)
    else:
        build = product.demo_for(visitor_os(request) or "-") or product.demo_for("any")
        if build is None and len(product.demo_builds) == 1:
            build = product.demo_builds[0]
        if build is None and product.demo_builds:
            messages.info(request, _("Выберите демо-версию для вашей операционной системы."))
            return redirect(product.get_absolute_url() + "#demo")
    if build is None:
        raise Http404
    return _serve_file(request, product, build.file, counter="demo_download_count")


def release_names(name):
    """Под какими именами файл доступен по адресу /downloads/<slug>/<имя>: своё имя и имя без
    случайного суффикса, который Django вставляет при совпадении имён перед первой точкой
    (App-2_AbC1234.2.0-setup.exe → App-2.2.0-setup.exe)."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    names = {base}
    for m in re.finditer(r"_[A-Za-z0-9]{7}(?=\.|$)", base):
        names.add(base[:m.start()] + base[m.end():])
    return names


def update_manifest(request, slug):
    """Манифест онлайн-обновлений: /downloads/<slug>/updates.json — без языкового префикса,
    без перенаправлений и страниц входа, ровно те байты, что загружены в Панели."""
    product = Product.by_update_key(slug)
    if product is None or not product.is_published or not product.update_manifest:
        raise Http404
    response = HttpResponse(product.update_manifest.encode("utf-8"), content_type="application/json; charset=utf-8")
    response["Cache-Control"] = "no-cache"
    response["X-Content-Type-Options"] = "nosniff"
    if product.update_manifest_at:
        response["Last-Modified"] = http_date(product.update_manifest_at.timestamp())
    return response


def release_file(request, slug, filename):
    """Файл релиза по имени: /downloads/<slug>/<имя>. Так на файлы ссылается манифест обновлений.
    Права те же, что у обычного скачивания: платный файл — после покупки, демо — всем."""
    product = Product.by_update_key(slug)
    if product is None or not product.is_visible_to(request.user):
        raise Http404
    files = product.release_files()
    # Сначала точное имя, потом — без суффикса Django
    match = next((f for f in files if f[0].name.replace("\\", "/").rsplit("/", 1)[-1] == filename), None)
    match = match or next((f for f in files if filename in release_names(f[0].name)), None)
    if match is None:
        raise Http404
    fieldfile, is_demo = match
    if is_demo:
        return _serve_file(request, product, fieldfile, counter="demo_download_count")
    if not product.is_available_to(request.user):
        messages.info(request, _("Этот продукт платный. Купите его, чтобы скачать."))
        return redirect(product)
    return _serve_file(request, product, fieldfile)


def _serve_file(request, product, fieldfile, counter="download_count"):
    filename = fieldfile.name.rsplit("/", 1)[-1]
    if settings.DOWNLOADS_ACCEL_PREFIX:
        # Продакшен: права проверены здесь, сам файл отдаёт nginx из internal-локации
        if not fieldfile.storage.exists(fieldfile.name):
            raise Http404
        _count_download(request, product, counter)
        response = HttpResponse(content_type="application/octet-stream")
        response["X-Accel-Redirect"] = settings.DOWNLOADS_ACCEL_PREFIX.rstrip("/") + "/" + quote(fieldfile.name)
        response["Content-Disposition"] = content_disposition_header(True, filename)
        return response
    try:
        handle = fieldfile.open("rb")
    except FileNotFoundError:
        raise Http404
    _count_download(request, product, counter)
    return FileResponse(handle, as_attachment=True, filename=filename)
