import re
from urllib.parse import quote

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import F, Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import content_disposition_header, http_date
from django.utils.translation import gettext as _

from core.utils import client_ip


from .models import Product, ProductTopic


def product_list(request, kind=None):
    products = Product.objects.filter(is_published=True).prefetch_related("builds")
    if kind:
        products = products.filter(kind=kind)

    query = request.GET.get("q", "").strip()
    if query:
        products = products.filter(
            Q(title__icontains=query) | Q(short_description__icontains=query) | Q(genre__icontains=query)
            | Q(short_description_en__icontains=query) | Q(short_description_uk__icontains=query)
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
    # Поиск, фильтры, сортировка и страницы 2+ — те же продукты: в индекс не пускаем, канонический адрес — без параметров
    filtered = bool(query or platform or stage or sort != "new" or page.number > 1)
    return render(
        request,
        "catalog/list.html",
        {
            "noindex": filtered,
            "intro": None if filtered else _category_intro(kind),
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


def bundle_detail(request, slug):
    """Набор продуктов: одна покупка — лицензии на все продукты набора."""
    from accounts.roles import is_admin

    from .models import ProductBundle

    bundles = ProductBundle.objects.all() if is_admin(request.user) else ProductBundle.objects.filter(is_published=True)
    bundle = get_object_or_404(bundles.prefetch_related("products"), slug=slug)
    products = list(bundle.products.all())
    owned = bool(products) and all(p.is_owned_by(request.user) for p in products)
    pay = bundle.payment_options(request.user)
    total = bundle.separate_total
    return render(request, "catalog/bundle.html", {
        "bundle": bundle,
        "products": products,
        "owned": owned,
        "pay": pay,
        "separate_total": total if total > bundle.price else None,
        "corporate_url": reverse("core:contact") + "?topic=corporate",
        "noindex": not bundle.is_published,
    })


def _wants_hardware_code(product):
    from payments.diskforge import product_wants_code

    return product_wants_code(product)


def _group_editions(editions):
    """Издания по группам подписок («Для дома», «Для бизнеса»…) в порядке групп; без группы — в конце."""
    groups = {}
    for x in editions:
        groups.setdefault(x["edition"].group, []).append(x)
    ordered = sorted(groups.items(), key=lambda kv: (kv[0] is None, kv[0].order if kv[0] else 0,
                                                     kv[0].pk if kv[0] else 0))
    return ordered if any(g for g, _ in ordered) else [(None, editions)] if editions else []


def _corporate_url(product):
    from payments.views import corporate_url

    return corporate_url(product)


def _category_intro(kind):
    """Текст раздела под списком: из Панели (Тексты каталога) или стандартный, плюс ссылки на продукты раздела."""
    from core.models import CatalogTexts

    name = {Product.Kind.SOFTWARE: "software", Product.Kind.GAME: "games"}.get(kind, "all")
    published = Product.objects.filter(is_published=True)
    if kind:
        published = published.filter(kind=kind)
    featured = list(published.order_by("-is_featured", "-download_count")[:4])
    return {"text": CatalogTexts.load().text(name), "name": name, "products": featured}


def _breadcrumbs(request, items):
    """JSON-LD BreadcrumbList: [(название, адрес)]."""
    return {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": i, "name": str(name), "item": request.build_absolute_uri(url)}
        for i, (name, url) in enumerate(items, 1)]}


def _json_ld(data):
    import json

    from django.utils.safestring import mark_safe

    text = json.dumps(data, ensure_ascii=False)
    return mark_safe(text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))


def topic_detail(request, slug, topic):
    """Раздел продукта под поисковый запрос: /catalog/<продукт>/guides/<раздел>/."""
    from django.urls import reverse

    product = get_object_or_404(Product, slug=slug)
    if not product.is_visible_to(request.user):
        raise Http404
    from accounts.roles import is_admin

    topics = product.topics.all() if is_admin(request.user) else product.topics.filter(is_published=True)
    item = get_object_or_404(topics, slug=topic)
    section = (reverse("catalog:games") if product.kind == Product.Kind.GAME else reverse("catalog:software"))
    crumbs = _breadcrumbs(request, [
        (_("Каталог"), reverse("catalog:list")),
        (product.get_kind_display(), section),
        (product.title, product.get_absolute_url()),
        (item.loc_title, item.get_absolute_url()),
    ])
    article = {
        "@context": "https://schema.org", "@type": "TechArticle" if product.kind == Product.Kind.SOFTWARE else "Article",
        "headline": item.loc_title, "description": item.loc_summary, "inLanguage": request.LANGUAGE_CODE,
        "dateModified": item.updated_at.isoformat(), "url": request.build_absolute_uri(item.get_absolute_url()),
        "about": {"@type": "VideoGame" if product.kind == Product.Kind.GAME else "SoftwareApplication",
                  "name": product.title, "url": request.build_absolute_uri(product.get_absolute_url())},
        "publisher": {"@type": "Organization", "name": "TechVault", "url": request.build_absolute_uri("/")},
    }
    return render(request, "catalog/topic.html", {
        "product": product,
        "topic": item,
        "others": [t for t in topics if t.pk != item.pk],
        "noindex": not item.is_published,
        "structured_data": _json_ld([article, crumbs]),
        "cover_url": request.build_absolute_uri(product.cover.url) if product.cover else "",
    })


def product_detail(request, slug):
    product = get_object_or_404(Product.objects.prefetch_related("builds"), slug=slug)
    if not product.is_visible_to(request.user):
        raise Http404
    related = Product.objects.filter(is_published=True, kind=product.kind).exclude(pk=product.pk)[:3]
    has_access = product.is_available_to(request.user)
    owned = product.is_owned_by(request.user)
    os_name = visitor_os(request)
    download_buttons, other_downloads = _download_options(product, has_access, owned, os_name)
    # Альфа/бета не для тестировщика: вместо кнопок скачивания — вход или заявка на участие в тестировании
    blocked = product.download_blocked_for(request.user)
    testing_locked = blocked and (product.has_downloads or product.has_demo)
    if testing_locked:
        download_buttons, other_downloads = [], []
    pay = product.payment_options(request.user)
    card_enabled, invoices_enabled = pay["card"], pay["invoice"]
    from payments import pricing

    from .reviews import ReviewForm

    if "promo" in request.GET:
        # Ссылка из рассылки или от блогера: …/diskforge/?promo=WINTER25
        promo, error = pricing.find_promo(request.GET["promo"], product)
        if promo:
            pricing.remember_promo(request, promo.code)
        elif error:
            messages.error(request, error)
    # Издания: купившему одно можно докупить другое; «цена по запросу» — только корпоративный заказ
    purchased = product.is_purchased_by(request.user)
    license_ = product.license_for(request.user) if purchased else None
    renewable = bool(license_ and license_.renewable and not license_.bundle_id)
    owned_editions = product.purchased_edition_ids(request.user) if purchased and product.active_editions else set()
    if renewable:
        # Срок подходит к концу — это издание можно купить снова (новый срок начнётся после текущего)
        owned_editions.discard(license_.edition_id or (product.default_edition.pk if product.default_edition else None))
    editions = [{"edition": e, "quote": q, "owned": e.pk in owned_editions}
                for e, q in pricing.edition_quotes(product, request)]
    for_sale = [x for x in editions if x["quote"] and not x["owned"]]
    selected = next((x for x in for_sale if str(x["edition"].pk) == request.GET.get("edition", "")), None)
    selected = selected or next((x for x in for_sale if x["edition"].is_default), for_sale[0] if for_sale else None)
    quote = selected["quote"] if selected else pricing.quote(product, request)
    # Лицензии нет (или куплено не каждое издание) — можно купить
    not_owned = not owned or (purchased and bool(for_sale)) or renewable
    if editions and not for_sale:
        not_owned = False

    my_review = product.reviews.filter(user=request.user).first() if request.user.is_authenticated else None
    can_review = product.can_review(request.user)
    return render(
        request,
        "catalog/detail.html",
        {
            "product": product,
            "related": related,
            "has_access": has_access,
            "owned": owned,
            "purchased": purchased,
            "editions": editions,
            "ask_hardware_code": _wants_hardware_code(product),
            "has_per_unit": any(x["edition"].per_unit for x in editions),
            "edition_groups": _group_editions(editions),
            "license": license_,
            "renewable": renewable,
            "expired_license": None if purchased else product.last_expired_license(request.user),
            "bundles": product.bundles.filter(is_published=True).prefetch_related("products"),
            "editions_for_sale": for_sale,
            # Есть и бессрочные, и срочные издания — покупатель сначала выбирает тип лицензии
            "choose_kind": len({x["edition"].is_timed for x in editions}) > 1,
            "choose_kind_for_sale": len({x["edition"].is_timed for x in for_sale}) > 1,
            # Цены изданий разные — в панели покупки «от …»
            "price_from_quote": (min((x["quote"] for x in for_sale), key=lambda q: q.price)
                                 if len({x["quote"].price for x in for_sale}) > 1 else None),
            "selected_edition": selected["edition"] if selected else None,
            "owned_edition_names": [x["edition"].loc_name for x in editions if x["owned"]],
            "corporate_url": (_corporate_url(product) if (product.corporate_orders or product.price_on_request)
                              and not product.is_free else ""),
            "visitor_os": os_name,
            "download_buttons": download_buttons,
            "demo_button": next((o for o in download_buttons if o["demo"]), None),
            "other_downloads": other_downloads,
            "testing_locked": testing_locked,
            "is_tester": product.is_tester(request.user),
            "invoices_enabled": invoices_enabled,
            "card_enabled": card_enabled,
            "contact_enabled": pay["contact"],
            # Пока идёт закрытое тестирование, купить можно только тем, кто может скачать
            "can_buy": product.has_downloads and not_owned and any(pay.values()) and not blocked,
            "cover_url": request.build_absolute_uri(product.cover.url) if product.cover else "",
            "structured_data": _structured_data(request, product),
            "topics": product.topics.filter(is_published=True),
            "quote": quote,
            "reviews": product.reviews.filter(is_published=True).select_related("user__profile")[:30],
            "my_review": my_review,
            "can_review": can_review,
            "review_form": ReviewForm(instance=my_review) if can_review else None,
        },
    )


def _download_options(product, has_access, owned, os_name):
    """Кнопки скачивания. Возвращает (кнопки, остальные варианты): полная версия и рядом демо — под систему
    посетителя, а прочие ОС и общий архив — в списке «Другие версии».
    Если систему не определить и общего файла нет, кнопки — все варианты."""
    from django.urls import reverse

    shareware = product.is_shareware and not owned

    # Платная программа скачивается свободно, но работает по лицензии — об этом подсказка у кнопки
    hint = ""
    if shareware:
        hint = (_("После пробного периода для этой версии нужна лицензия. Если у вас её нет, лицензию нужно приобрести.")
                if product.trial_days else
                _("Для работы этой версии нужна лицензия. Если у вас её нет, лицензию нужно приобрести."))

    def option(url, os_code, os_label, size, demo):
        if demo:
            text = _("Демо-версия")
        else:
            text = _("Скачать актуальную версию") if shareware else _("Скачать")
        if os_label:
            text = f"{text} · {os_label}"
        return {"url": url, "os": os_code, "text": text, "size": size, "demo": demo, "hint": "" if demo else hint}

    full, demo = [], []
    if has_access and product.has_downloads:
        for b in product.os_builds:
            full.append(option(reverse("catalog:download_os", args=[product.slug, b.os]), b.os,
                               b.get_os_display(), b.file_size, False))
        if product.file:
            full.append(option(reverse("catalog:download", args=[product.slug]), "any",
                               _("общий архив") if product.os_builds else "", product.file_size, False))
    if product.has_demo and not owned:
        for b in product.demo_builds:
            demo.append(option(reverse("catalog:demo_os", args=[product.slug, b.os]), b.os,
                               b.get_os_display() if b.os != "any" else "", b.file_size, True))

    def suitable(options):
        if len(options) < 2:
            return options
        found = (next((o for o in options if os_name and o["os"] == os_name), None)
                 # Под систему посетителя отдельной сборки нет — общий файл, если он есть
                 or next((o for o in options if o["os"] == "any"), None))
        return [found] if found else options

    buttons = suitable(full) + suitable(demo)
    rest = [o for o in full + demo if o not in buttons]
    return buttons, rest


def _structured_data(request, product):
    """Разметка schema.org для поисковиков: продукт с ценой, вопросы и ответы, «хлебные крошки» (JSON-LD)."""
    oses = [b.get_os_display() for b in product.os_builds] or (
        [product.get_platform_display()] if product.platform != "cross" else ["Windows", "Linux", "macOS"])
    data = {
        "@context": "https://schema.org",
        "@type": "VideoGame" if product.kind == Product.Kind.GAME else "SoftwareApplication",
        "name": product.title,
        "description": product.loc_short_description,
        "url": request.build_absolute_uri(product.get_absolute_url()),
        "softwareVersion": product.version,
        "operatingSystem": ", ".join(oses),
        "applicationCategory": "GameApplication" if product.kind == Product.Kind.GAME else "UtilitiesApplication",
        "offers": {
            "@type": "Offer",
            "price": f"{product.sale_price:.2f}",
            "priceCurrency": product.currency,
            "availability": "https://schema.org/InStock" if product.has_downloads else "https://schema.org/PreOrder",
            "url": request.build_absolute_uri(product.get_absolute_url()),
        },
    }
    if product.price_on_request:
        data.pop("offers")  # цены нет — предложения без цены поисковики не принимают
        if product.developer:
            data["author"] = {"@type": "Person", "name": product.developer}
        if product.cover:
            data["image"] = request.build_absolute_uri(product.cover.url)
        return data
    if product.sale:
        data["offers"]["priceValidUntil"] = product.sale.ends_at.date().isoformat()
    priced = [e for e in product.active_editions if e.price is not None]
    if priced:
        # Издания — отдельные предложения со своей ценой (Personal, Technician…)
        from payments.pricing import quote

        base = data["offers"]
        data["offers"] = [{**base, "name": f"{product.title} {e.loc_name}",
                           "price": f"{quote(product, code='', edition=e).price:.2f}"} for e in priced]
    if product.developer:
        data["author"] = {"@type": "Person", "name": product.developer}
    if product.cover:
        data["image"] = request.build_absolute_uri(product.cover.url)
    if product.file_size:
        data["fileSize"] = f"{round(product.file_size / 1024 / 1024)} MB"
    summary = product.rating_summary
    if summary:
        data["aggregateRating"] = {"@type": "AggregateRating", "ratingValue": summary["avg"],
                                   "reviewCount": summary["count"], "bestRating": 5, "worstRating": 1}
        data["review"] = [
            {"@type": "Review", "author": {"@type": "Person", "name": r.user.username},
             "datePublished": r.created_at.date().isoformat(), "reviewBody": r.text,
             "reviewRating": {"@type": "Rating", "ratingValue": r.rating, "bestRating": 5}}
            for r in product.reviews.filter(is_published=True).select_related("user")[:5]]
    faq = [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}}
           for q, a in product.faq_items if a]
    from django.urls import reverse

    data = [data]
    if faq:
        # Вопросы и ответы — отдельной сущностью: поисковики показывают их прямо в выдаче
        data.append({"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": faq})
    section = reverse("catalog:games") if product.kind == Product.Kind.GAME else reverse("catalog:software")
    data.append(_breadcrumbs(request, [(_("Каталог"), reverse("catalog:list")), (product.get_kind_display(), section),
                                       (product.title, product.get_absolute_url())]))
    # Внутри <script> нельзя допустить «</script>» из текста продукта
    return _json_ld(data)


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


def _login_gate(request, product):
    """Альфа и бета — только назначенным тестировщикам. Гостя — на вход (вдруг это тестировщик),
    после входа — обратно к кнопкам скачивания; остальных — на страницу продукта с пояснением."""
    from django.contrib.auth.views import redirect_to_login

    if not product.download_blocked_for(request.user):
        return None
    if not request.user.is_authenticated:
        messages.info(request, _("Альфа- и бета-версии скачивают только тестировщики, назначенные разработчиком. "
                                 "Если вы тестировщик — войдите."))
        return redirect_to_login(product.get_absolute_url() + "#downloads")
    messages.info(request, _("Эта версия на закрытом тестировании: скачивать её могут только тестировщики, "
                             "назначенные разработчиком."))
    return redirect(product.get_absolute_url() + "#downloads")


def product_download(request, slug, os_name=None):
    """Скачивание основного файла или сборки для конкретной ОС (/download/windows/ и т.п.).
    Без указания ОС у продукта только со сборками под ОС отдаётся сборка под систему посетителя."""
    product = get_object_or_404(Product, slug=slug)
    if not product.is_visible_to(request.user):
        raise Http404
    if gate := _login_gate(request, product):
        return gate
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
    if gate := _login_gate(request, product):
        return gate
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
    Файлы, на которые ссылается опубликованный манифест, — всем (и для альфы/беты): программа
    скачивает обновление без входа, cookie и перенаправлений, а платные функции ограничивает
    её собственная лицензия. Остальное: альфа и бета — только после входа, демо — всем,
    платные файлы — после покупки."""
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
    if filename in product.manifest_file_names():
        return _serve_file(request, product, fieldfile, counter="demo_download_count" if is_demo else "download_count")
    if gate := _login_gate(request, product):
        return gate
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
