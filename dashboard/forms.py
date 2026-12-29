import uuid

from django import forms
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.db.models import Q
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _

from accounts.models import Role
from catalog.models import Product, ProductBuild, Upload
from core.images import MultipleImageField
from core.models import LANGS, HomeSettings, Page
from forum.models import Category, CategoryAccess, Subforum


class ProductForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = [
            "kind", "title", "slug", "genre",
            "short_description", "short_description_en", "short_description_uk",
            "description", "description_en", "description_uk", "badge", "badge_en", "badge_uk",
            "features", "features_en", "features_uk", "video_url",
            "highlights", "highlights_en", "highlights_uk", "comparison", "comparison_en", "comparison_uk",
            "faq", "faq_en", "faq_uk", "developer",
            "version", "release_stage", "platform", "price", "distribution", "trial_days", "demo_note",
            "license_term", "license_devices", "license_updates", "license_note", "license_note_en", "license_note_uk",
            "pay_card", "pay_invoice", "pay_contact", "corporate_orders", "price_on_request",
            "cover", "file", "changelog", "changelog_en", "changelog_uk",
            "system_requirements", "system_requirements_en", "system_requirements_uk", "update_slug",
            "is_featured", "is_published", "for_testers",
            "seo_title", "seo_title_en", "seo_title_uk", "seo_description", "seo_description_en", "seo_description_uk",
        ]
        widgets = {
            **{f"description{sfx}": forms.Textarea(attrs={"rows": 10}) for sfx in ("", "_en", "_uk")},
            **{f"changelog{sfx}": forms.Textarea(attrs={"rows": 6}) for sfx in ("", "_en", "_uk")},
            **{f"system_requirements{sfx}": forms.Textarea(attrs={"rows": 6}) for sfx in ("", "_en", "_uk")},
            **{f"license_note{sfx}": forms.Textarea(attrs={"rows": 3}) for sfx in ("", "_en", "_uk")},
            **{f"features{sfx}": forms.Textarea(attrs={"rows": 4}) for sfx in ("", "_en", "_uk")},
            **{f"{name}{sfx}": forms.Textarea(attrs={"rows": 6}) for name in ("highlights", "comparison", "faq")
               for sfx in ("", "_en", "_uk")},
        }
        help_texts = {"slug": _("Часть адреса страницы. Оставьте пустым — заполнится из названия.")}

    # Файл, загруженный по частям (static/js/chunked-upload.js); заменяет поле «файл»
    upload_id = forms.UUIDField(required=False, widget=forms.HiddenInput)
    update_manifest_file = forms.FileField(
        label=_("Манифест обновлений (updates.json)"), required=False,
        widget=forms.FileInput(attrs={"accept": ".json,application/json"}))
    update_manifest_clear = forms.BooleanField(label=_("Отключить онлайн-обновления (удалить манифест)"),
                                               required=False)

    MAX_MANIFEST = 1024 * 1024
    screenshots = MultipleImageField(
        label=_("Добавить скриншоты"), max_files=20,
        help_text=_("Можно выбрать сразу несколько: JPG, PNG, WebP или GIF до 10 МБ каждый. "
                    "Картинки уменьшаются до 1920 px, метаданные удаляются."),
    )

    def __init__(self, *args, user=None, site_url="", **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.manifest_text = None
        product = self.instance
        url = f"{site_url.rstrip('/')}{product.update_manifest_path}" if product.update_key else ""
        help_parts = [str(_("Файл, который программа проверяет при поиске обновлений. Сайт отдаёт его без "
                            "изменений, поэтому подпись остаётся верной. Загружайте манифест последним — после "
                            "файлов релиза. Ссылки на файлы в манифесте: %(url)s<имя файла>.")
                          % {"url": f"{site_url.rstrip('/')}/downloads/{product.update_key or '…'}/"})]
        if product.update_manifest:
            version = product.update_manifest_version
            help_parts.append(str(_("Сейчас: %(state)s, адрес %(url)s")
                                  % {"state": (_("версия %(v)s") % {"v": version}) if version else _("загружен"),
                                     "url": url}))
        else:
            self.fields.pop("update_manifest_clear")
            if url:
                help_parts.append(str(_("Адрес после загрузки: %(url)s") % {"url": url}))
        self.fields["update_manifest_file"].help_text = " ".join(help_parts)
        self.upload = None
        self.build_uploads = {}
        self.fields["slug"].required = False
        self.fields["distribution"].required = False
        self.fields["file"].help_text = _(
            "Большие файлы загружаются по частям с индикатором прогресса; при обрыве связи загрузка "
            "продолжится. Можно сохранять форму после того, как загрузка завершится. "
            "Для кроссплатформенного продукта сюда можно загрузить общий архив для всех ОС или оставить поле пустым.")
        self.fields["upload_id"].widget.attrs["data-upload-for"] = "file"

        # Полная версия под Windows / Linux / macOS и демо-версия — сразу после основного файла
        builds = {(b.edition, b.os): b for b in self.instance.builds.all()} if self.instance.pk else {}
        fields = {}
        for name, field in self.fields.items():
            fields[name] = field
            if name == "file":
                for slot, (edition, os_name, label, help_text) in self.build_slots().items():
                    build = builds.get((edition, os_name))
                    attrs = {"data-os-build": os_name} if os_name != ProductBuild.OS.ANY else {}
                    fields[slot] = forms.FileField(
                        label=label, required=False, help_text=help_text,
                        initial=build.file if build else None, widget=forms.ClearableFileInput(attrs=attrs))
                    fields[f"{slot}_upload"] = forms.UUIDField(
                        required=False, widget=forms.HiddenInput(attrs={"data-upload-for": slot}))
        # Онлайн-обновления — одним блоком в конце формы
        tail = {k: fields.pop(k) for k in ("update_slug", "update_manifest_file", "update_manifest_clear") if k in fields}
        fields.update(tail)
        self.fields = fields

    @staticmethod
    def build_slots():
        """Поля формы для отдельных файлов: имя → (издание, ОС, подпись, подсказка)."""
        OS, FULL, DEMO = ProductBuild.OS, ProductBuild.Edition.FULL, ProductBuild.Edition.DEMO
        os_list = [(OS.WINDOWS, "Windows"), (OS.LINUX, "Linux"), (OS.MACOS, "macOS")]
        slots = {}
        for os_name, os_label in os_list:
            slots[f"build_{os_name}"] = (FULL, os_name, _("Файл для %(os)s") % {"os": os_label},
                                         _("Для кроссплатформенного продукта: установщик или архив под эту ОС."))
        slots["demo_any"] = (DEMO, OS.ANY, _("Демо-версия"),
                             _("Бесплатная демо-версия, её может скачать любой посетитель."))
        for os_name, os_label in os_list:
            slots[f"demo_{os_name}"] = (DEMO, os_name, _("Демо-версия для %(os)s") % {"os": os_label},
                                        _("Для кроссплатформенного продукта: демо-версия под эту ОС."))
        return slots

    def _complete_upload(self, upload_id):
        upload = Upload.objects.filter(pk=upload_id, user=self.user).first()
        if upload is None:
            raise forms.ValidationError(_("Загрузка файла не найдена — выберите файл ещё раз."))
        if not upload.is_complete:
            raise forms.ValidationError(_("Файл ещё загружается — дождитесь окончания загрузки."))
        return upload

    def clean_update_manifest_file(self):
        """Только корректный JSON в UTF-8: страницу входа или HTML программа не примет."""
        import json

        f = self.cleaned_data.get("update_manifest_file")
        if not f:
            return f
        if f.size > self.MAX_MANIFEST:
            raise forms.ValidationError(_("Манифест больше 1 МБ — это не похоже на updates.json."))
        raw = f.read()
        try:
            text = raw.decode("utf-8")
            data = json.loads(text)
        except (UnicodeDecodeError, ValueError):
            raise forms.ValidationError(_("Это не JSON-файл: проверьте, что загружаете updates.json."))
        if not isinstance(data, dict):
            raise forms.ValidationError(_("В манифесте должен быть JSON-объект { … }."))
        self.manifest_text = text
        return f

    def save_manifest(self, product):
        """Сохраняет новый манифест или отключает обновления. Возвращает (имена файлов, на которые
        манифест ссылается, но которых нет у продукта; новое имя в адресе обновлений или "").
        Если все ссылки в манифесте ведут на /downloads/<другое имя>/ (программа проверяет обновления
        по нему), это имя ставится в «Имя в адресе обновлений» — иначе программа манифест не найдёт."""
        from django.utils import timezone

        from catalog.models import manifest_content, manifest_links

        if self.manifest_text is not None:
            product.update_manifest = self.manifest_text
            product.update_manifest_at = timezone.now()
            product.save(update_fields=["update_manifest", "update_manifest_at"])
        elif self.cleaned_data.get("update_manifest_clear"):
            product.update_manifest = ""
            product.update_manifest_at = None
            product.save(update_fields=["update_manifest", "update_manifest_at"])
            return [], ""
        if self.manifest_text is None:
            return [], ""
        links = manifest_links(manifest_content(self.manifest_text))
        keys = {key for key, _name in links}
        new_key = ""
        if len(keys) == 1:
            key = keys.pop()
            taken = Product.objects.exclude(pk=product.pk).filter(Q(update_slug=key) | Q(slug=key)).exists()
            if key != product.update_key and not taken:
                product.update_slug = "" if key == product.slug else key
                product.save(update_fields=["update_slug"])
                new_key = key
        from catalog.views import release_names

        have = set()
        for fieldfile, _demo in product.release_files():
            have |= release_names(fieldfile.name)
        names = {name for key, name in links if key == product.update_key}
        return sorted(n for n in names if n not in have), new_key

    def clean_update_slug(self):
        value = self.cleaned_data.get("update_slug") or ""
        if value and value != self.instance.slug:
            clash = Product.objects.exclude(pk=self.instance.pk).filter(Q(update_slug=value) | Q(slug=value))
            if clash.exists():
                raise forms.ValidationError(_("Это имя уже занято другим продуктом."))
        return value

    def clean_distribution(self):
        return self.cleaned_data.get("distribution") or Product.Distribution.STANDARD

    def clean_upload_id(self):
        upload_id = self.cleaned_data.get("upload_id")
        if not upload_id:
            return None
        self.upload = self._complete_upload(upload_id)
        return upload_id

    def clean(self):
        data = super().clean()
        for slot in self.build_slots():
            upload_id = data.get(f"{slot}_upload")
            if upload_id:
                try:
                    self.build_uploads[slot] = self._complete_upload(upload_id)
                except forms.ValidationError as exc:
                    self.add_error(slot, exc)
        return data

    def save_builds(self, product):
        """Сохраняет отдельные файлы: загруженный по частям, обычный (без JavaScript) или удаление."""
        from catalog.models import file_in_use

        from .uploads import attach_upload

        for slot, (edition, os_name, _label, _help) in self.build_slots().items():
            build = ProductBuild.objects.filter(product=product, edition=edition, os=os_name).first() or ProductBuild(
                product=product, edition=edition, os=os_name)
            value = self.cleaned_data.get(slot)
            if slot in self.build_uploads:
                attach_upload(self.build_uploads[slot], build)
            elif value:  # обычная отправка файла в форме
                old = build.file.name if build.file else ""
                build.file = value
                build.save()
                if old and old != build.file.name and not file_in_use(old):
                    build.file.storage.delete(old)
            elif value is False and build.pk:  # отмечено «Очистить»
                build.delete()

    def clean_slug(self):
        slug = self.cleaned_data.get("slug") or slugify(self.cleaned_data.get("title", "")) or uuid.uuid4().hex[:8]
        clash = Product.objects.filter(slug=slug).exclude(pk=self.instance.pk)
        if clash.exists():
            if self.cleaned_data.get("slug"):
                raise forms.ValidationError(_("Такой адрес уже занят."))
            slug = f"{slug}-{uuid.uuid4().hex[:4]}"
        return slug


class CategoryForm(forms.ModelForm):
    class Meta:
        model = Category
        fields = ["title", "slug", "description", "order"]


class SubforumForm(forms.ModelForm):
    class Meta:
        model = Subforum
        fields = ["category", "title", "slug", "description", "order"]
        help_texts = {"slug": _("Латиница, цифры и дефис; уникален внутри главной темы.")}

    def clean_slug(self):
        slug = self.cleaned_data["slug"]
        if slug == "new":
            raise forms.ValidationError(_("Этот адрес зарезервирован, выберите другой."))
        return slug

    def clean(self):
        data = super().clean()
        cat, slug = data.get("category"), data.get("slug")
        if cat and slug and Subforum.objects.filter(category=cat, slug=slug).exclude(pk=self.instance.pk).exists():
            self.add_error("slug", _("В этой главной теме уже есть подтема с таким адресом."))
        return data


class RoleForm(forms.ModelForm):
    """Группа пользователей: название, права и доступ к каждому разделу форума."""

    key = forms.SlugField(
        label=_("Ключ"), max_length=150, required=False,
        help_text=_("Латиница, цифры и дефис. Оставьте пустым — будет создан автоматически."),
    )

    PERMISSION_FIELDS = ["can_access_dashboard", "can_moderate_forum", "free_access_paid", "can_see_test_builds",
                         "is_default"]

    class Meta:
        model = Role
        fields = ["title", "key", "description", "color", "order", "can_access_dashboard", "can_moderate_forum",
                  "free_access_paid", "can_see_test_builds", "is_default"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["key"].initial = self.instance.group.name
            if self.instance.is_system:
                self.fields["key"].disabled = True
                self.fields["can_access_dashboard"].disabled = True
                self.fields["can_access_dashboard"].help_text = _(
                    "Группа «Администраторы» всегда имеет доступ к панели, чтобы не потерять управление сайтом.")
        levels = {}
        if self.instance.pk:
            levels = dict(self.instance.forum_access.values_list("category_id", "level"))
        self.categories = list(Category.objects.order_by("order", "title"))
        for cat in self.categories:
            self.fields[f"forum_{cat.pk}"] = forms.ChoiceField(
                label=cat.title, choices=CategoryAccess.Level.choices,
                initial=levels.get(cat.pk, CategoryAccess.Level.WRITE),
            )

    # Группы полей для шаблона
    def main_fields(self):
        return [self[name] for name in ["title", "key", "description", "color", "order"]]

    def permission_fields(self):
        return [self[name] for name in self.PERMISSION_FIELDS]

    def forum_fields(self):
        return [(cat, self[f"forum_{cat.pk}"]) for cat in self.categories]

    def clean_key(self):
        if self.instance.pk and self.instance.is_system:
            return self.instance.group.name
        key = self.cleaned_data.get("key") or slugify(self.cleaned_data.get("title", "")) or f"group-{uuid.uuid4().hex[:6]}"
        clash = Group.objects.filter(name=key)
        if self.instance.pk:
            clash = clash.exclude(pk=self.instance.group_id)
        if clash.exists():
            raise forms.ValidationError(_("Группа с таким ключом уже есть."))
        return key

    def clean(self):
        cleaned = super().clean()
        if self.instance.pk and self.instance.is_default and not cleaned.get("is_default"):
            self.add_error("is_default", _("Должна остаться группа по умолчанию. Назначьте её в другой группе."))
        if self.instance.pk and self.instance.is_system:
            cleaned["can_access_dashboard"] = True
        return cleaned

    @transaction.atomic
    def save(self, commit=True):
        role = super().save(commit=False)
        key = self.cleaned_data["key"]
        if role.pk:
            group = role.group
            if group.name != key:
                group.name = key
                group.save(update_fields=["name"])
        else:
            role.group = Group.objects.create(name=key)
        role.save()
        for cat in self.categories:
            level = self.cleaned_data[f"forum_{cat.pk}"]
            if level == CategoryAccess.Level.WRITE:
                CategoryAccess.objects.filter(role=role, category=cat).delete()
            else:
                CategoryAccess.objects.update_or_create(role=role, category=cat, defaults={"level": level})
        return role


class HomeSettingsForm(forms.ModelForm):
    """Главная страница. Пустое поле — стандартный текст сайта; заполнен только RU — он на всех языках."""

    # (поле, стандартный текст для подсказки)
    DEFAULTS = {
        "eyebrow": _("Профессиональные программы и симуляторы"),
        "title": _("Надёжные программы.\nЖивые миры."),
        "lead": _("Инструменты для резервного копирования, восстановления и клонирования дисков.\n"
                  "Открытый морской мир с конструктором собственных кораблей."),
        "button1": _("Смотреть продукты"),
        "button2": _("Смотреть обзор"),
        "featured_title": _("Наши продукты"),
    }
    MAX_IMAGE = 5 * 1024 * 1024

    class Meta:
        model = HomeSettings
        fields = (
            [f"announcement_{l}" for l in LANGS] + ["announcement_url"]
            + [f"eyebrow_{l}" for l in LANGS] + [f"title_{l}" for l in LANGS] + [f"lead_{l}" for l in LANGS]
            + [f"button1_{l}" for l in LANGS] + ["button1_url"]
            + [f"button2_{l}" for l in LANGS] + ["button2_url"]
            + ["hero_image", "show_stats", "show_featured"] + [f"featured_title_{l}" for l in LANGS]
            + ["show_latest", "show_forum"]
        )
        # Заголовок бывает в две строки (как стандартный) — однострочное поле потеряло бы перенос
        widgets = {f"{name}_{l}": forms.Textarea(attrs={"rows": rows})
                   for name, rows in (("title", 2), ("lead", 3)) for l in LANGS}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, default in self.DEFAULTS.items():
            self.fields[f"{name}_ru"].help_text = _("Пусто — «%(text)s».") % {"text": default}
        for name in list(self.DEFAULTS) + ["announcement"]:
            for lang in ("en", "uk"):
                self.fields[f"{name}_{lang}"].help_text = _("Пусто — русский вариант (или стандартный перевод).")
        self.fields["announcement_ru"].help_text = _("Полоса над главным блоком. Пусто — объявления нет.")
        for name in ("announcement_url", "button1_url", "button2_url"):
            self.fields[name].help_text = _("Адрес на сайте (например /catalog/) или полная ссылка https://…")
        self.fields["button1_url"].help_text += " " + str(_("Пусто — все продукты."))
        self.fields["button2_url"].help_text += " " + str(_("Например, ссылка на видеообзор. Пусто — второй кнопки нет."))

    def _clean_url(self, name):
        url = (self.cleaned_data.get(name) or "").strip()
        if url and not (url.startswith("/") and not url.startswith("//") or url.startswith(("https://", "http://"))):
            raise forms.ValidationError(_("Ссылка должна начинаться с / или https://"))
        return url

    def clean_announcement_url(self):
        return self._clean_url("announcement_url")

    def clean_button1_url(self):
        return self._clean_url("button1_url")

    def clean_button2_url(self):
        return self._clean_url("button2_url")

    def clean_hero_image(self):
        image = self.cleaned_data.get("hero_image")
        if isinstance(image, UploadedFile) and image.size > self.MAX_IMAGE:
            raise forms.ValidationError(_("Картинка больше 5 МБ."))
        return image

    def save(self, commit=True):
        old = HomeSettings.objects.filter(pk=1).values_list("hero_image", flat=True).first()
        obj = super().save(commit)
        if commit and old and old != obj.hero_image.name:
            obj.hero_image.storage.delete(old)
        return obj


class PageForm(forms.ModelForm):
    class Meta:
        model = Page
        fields = ["slug", "order", "title_ru", "title_en", "title_uk", "body_ru", "body_en", "body_uk",
                  "show_in_footer", "is_published"]
        widgets = {f"body_{lang}": forms.Textarea(attrs={"rows": 14}) for lang in ("ru", "en", "uk")}
        help_texts = {
            "body_ru": _("Пустая строка — новый абзац, «## » в начале строки — подзаголовок, «- » — пункт списка. "
                         "Ссылки и e-mail становятся кликабельными."),
            "body_en": _("Пусто — показывается русский текст."),
            "body_uk": _("Пусто — показывается русский текст."),
        }


class NewsForm(forms.ModelForm):
    MAX_IMAGE = 5 * 1024 * 1024

    class Meta:
        from news.models import News

        model = News
        fields = ["title_ru", "title_en", "title_uk", "slug", "tag", "product", "published_at", "is_published",
                  "image", "excerpt_ru", "excerpt_en", "excerpt_uk", "body_ru", "body_en", "body_uk"]
        widgets = {
            **{f"body_{lang}": forms.Textarea(attrs={"rows": 12}) for lang in LANGS},
            **{f"excerpt_{lang}": forms.Textarea(attrs={"rows": 2}) for lang in LANGS},
            "published_at": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        }
        help_texts = {
            "slug": _("Часть адреса новости. Пусто — заполнится из заголовка."),
            "published_at": _("Новость с датой в будущем появится на сайте в этот момент."),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["slug"].required = False
        self.fields["published_at"].input_formats = ["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"]
        for lang in ("en", "uk"):
            for name in ("title", "excerpt", "body"):
                self.fields[f"{name}_{lang}"].help_text = _("Пусто — показывается русский текст.")

    def clean_slug(self):
        from news.models import News

        slug = self.cleaned_data.get("slug") or slugify(self.cleaned_data.get("title_ru", ""), allow_unicode=False)
        slug = slug or uuid.uuid4().hex[:8]
        base, n = slug, 1
        while News.objects.filter(slug=slug).exclude(pk=self.instance.pk).exists():
            n += 1
            slug = f"{base}-{n}"
        return slug

    def clean_image(self):
        image = self.cleaned_data.get("image")
        if isinstance(image, UploadedFile) and image.size > self.MAX_IMAGE:
            raise forms.ValidationError(_("Картинка больше 5 МБ."))
        return image

    def save(self, commit=True):
        old = None
        if self.instance.pk and "image" in self.changed_data:
            from news.models import News

            old = News.objects.filter(pk=self.instance.pk).values_list("image", flat=True).first()
        obj = super().save(commit=commit)
        if commit and old and old != obj.image.name:
            obj.image.storage.delete(old)
        return obj


_DT = {"type": "datetime-local"}


def _dt_widget():
    return forms.DateTimeInput(attrs=_DT, format="%Y-%m-%dT%H:%M")


class _DiscountForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["products"].queryset = Product.objects.filter(price__gt=0).order_by("title")
        self.fields["products"].widget = forms.CheckboxSelectMultiple()
        self.fields["products"].widget.choices = self.fields["products"].choices
        self.fields["products"].help_text = _("Если не отмечено «на все платные продукты».")
        for name in ("starts_at", "ends_at"):
            self.fields[name].input_formats = ["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"]

    def clean(self):
        data = super().clean()
        if not data.get("all_products") and not data.get("products"):
            raise forms.ValidationError(_("Отметьте продукты или «на все платные продукты»."))
        start, end = data.get("starts_at"), data.get("ends_at")
        if start and end and end <= start:
            self.add_error("ends_at", _("Окончание должно быть позже начала."))
        return data


class SaleForm(_DiscountForm):
    class Meta:
        from payments.models import Sale

        model = Sale
        fields = ["title_ru", "title_en", "title_uk", "percent", "all_products", "products", "starts_at", "ends_at",
                  "show_countdown", "show_banner", "is_active"]
        widgets = {"starts_at": _dt_widget(), "ends_at": _dt_widget()}


class PromoCodeForm(_DiscountForm):
    class Meta:
        from payments.models import PromoCode

        model = PromoCode
        fields = ["code", "percent", "all_products", "products", "starts_at", "ends_at", "max_uses", "note", "is_active"]
        widgets = {"starts_at": _dt_widget(), "ends_at": _dt_widget()}

    def clean_code(self):
        import re

        code = self.cleaned_data["code"].strip().upper()
        if not re.fullmatch(r"[A-Z0-9_-]{3,32}", code):
            raise forms.ValidationError(_("От 3 до 32 символов: латинские буквы, цифры, «-» и «_»."))
        return code


class FestiveForm(forms.ModelForm):
    class Meta:
        model = HomeSettings
        fields = ["festive_effect", "festive_start", "festive_end", "festive_scope", "festive_intensity"]
        widgets = {"festive_start": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                   "festive_end": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}
        help_texts = {
            "festive_effect": _("«Автоматически»: Рождество и Новый год 15.12–14.01, Валентин 10–14.02, "
                                "Пасха — неделя до и после (православная и католическая), Хэллоуин 25–31.10."),
            "festive_start": _("Необязательно. Пусто — без ограничения."),
            "festive_end": _("Необязательно. Например, включите конфетти на время распродажи."),
        }

    def clean(self):
        data = super().clean()
        if data.get("festive_start") and data.get("festive_end") and data["festive_end"] < data["festive_start"]:
            self.add_error("festive_end", _("Дата окончания раньше даты начала."))
        return data


class ProductEditionForm(forms.ModelForm):
    class Meta:
        from catalog.models import ProductEdition

        model = ProductEdition
        fields = ["subscription_type", "price", "name", "name_en", "name_uk", "description", "description_en",
                  "description_uk", "features", "features_en", "features_uk", "is_default", "is_active", "order",
                  "per_unit", "diskforge_edition", "diskforge_lifetime", "diskforge_features"]
        widgets = {f"features{sfx}": forms.Textarea(attrs={"rows": 5}) for sfx in ("", "_en", "_uk")}

    def __init__(self, *args, product=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["diskforge_features"].required = False  # пусто — все функции
        self.product = product or self.instance.product
        self.fields["price"].help_text = _("В %(currency)s. Пусто — «цена по запросу»: вместо оплаты — корпоративный "
                                           "заказ.") % {"currency": self.product.currency}

    def clean(self):
        from catalog.models import ProductEdition

        data = super().clean()
        name, kind = (data.get("name") or "").strip(), data.get("subscription_type")
        if not name and not kind:
            self.add_error("name", _("Укажите название или выберите тип подписки."))
            return data
        others = ProductEdition.objects.filter(product=self.product).exclude(pk=self.instance.pk)
        if kind and others.filter(subscription_type=kind).exists():
            self.add_error("subscription_type", _("У этого продукта уже есть издание этого типа."))
        if name and others.filter(name__iexact=name).exists():
            self.add_error("name", _("У этого продукта уже есть издание с таким названием."))
        from diskforge_licensing.models import FEATURES

        features = [f.strip() for f in (data.get("diskforge_features") or "").split(",") if f.strip()]
        if data.get("diskforge_edition") and (not features or any(f not in FEATURES for f in features)
                                              or len(set(features)) != len(features)):
            self.add_error("diskforge_features", _("Через запятую, без повторов: %(list)s.") % {"list": ", ".join(FEATURES)})
        data["diskforge_features"] = ",".join(features) or "backup,restore,copy,export,flash"
        data["name"] = name
        return data

    def clean_price(self):
        price = self.cleaned_data["price"]
        if price is not None and price <= 0:
            raise forms.ValidationError(_("Цена должна быть больше нуля или пустой («по запросу»)."))
        return price


class ProductTopicForm(forms.ModelForm):
    class Meta:
        from catalog.models import ProductTopic

        model = ProductTopic
        fields = ["title", "title_en", "title_uk", "slug", "summary", "summary_en", "summary_uk",
                  "body", "body_en", "body_uk", "link_text", "link_text_en", "link_text_uk", "order", "is_published"]
        widgets = {
            **{f"body{sfx}": forms.Textarea(attrs={"rows": 14}) for sfx in ("", "_en", "_uk")},
            **{f"summary{sfx}": forms.Textarea(attrs={"rows": 2}) for sfx in ("", "_en", "_uk")},
        }

    def __init__(self, *args, product=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.product = product or self.instance.product

    def clean_slug(self):
        from catalog.models import ProductTopic

        slug = self.cleaned_data["slug"]
        if ProductTopic.objects.filter(product=self.product, slug=slug).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(_("У этого продукта уже есть раздел с таким адресом."))
        return slug


class CatalogTextsForm(forms.ModelForm):
    class Meta:
        from core.models import CatalogTexts

        model = CatalogTexts
        fields = ["all", "all_en", "all_uk", "software", "software_en", "software_uk", "games", "games_en", "games_uk"]
        widgets = {name: forms.Textarea(attrs={"rows": 8}) for name in fields}
        help_texts = {
            "all": _("150–300 слов: что есть в каталоге, для кого, как выбрать, что посмотреть в первую очередь. "
                     "«## » — подзаголовок, [текст](/ru/catalog/diskforge/) — ссылка. Пусто — стандартный короткий текст. "
                     "Под текстом сайт сам добавит ссылки на популярные продукты и цены."),
        }


class PressKitForm(forms.ModelForm):
    class Meta:
        from core.models import PressKitSettings

        model = PressKitSettings
        fields = ["enabled", "press_email", "review_keys", "about", "about_en", "about_uk",
                  "terms", "terms_en", "terms_uk"]
        widgets = {name: forms.Textarea(attrs={"rows": 4})
                   for name in ("about", "about_en", "about_uk", "terms", "terms_en", "terms_uk")}


class MarketingForm(forms.ModelForm):
    class Meta:
        from core.models import MarketingSettings

        model = MarketingSettings
        fields = ["analytics", "analytics_domain", "analytics_site_id", "analytics_script",
                  "google_verification", "bing_verification"]

    def clean(self):
        import re

        data = super().clean()
        kind = data.get("analytics")
        if kind == "plausible" and not data.get("analytics_domain"):
            self.add_error("analytics_domain", _("Для Plausible укажите домен сайта."))
        if kind == "umami" and not data.get("analytics_site_id"):
            self.add_error("analytics_site_id", _("Для Umami укажите Website ID."))
        script = data.get("analytics_script") or ""
        if script and not script.startswith("https://"):
            self.add_error("analytics_script", _("Адрес скрипта должен начинаться с https://"))
        for name in ("analytics_domain", "analytics_site_id", "google_verification", "bing_verification"):
            value = (data.get(name) or "").strip()
            if value and not re.fullmatch(r"[A-Za-z0-9._:-]+", value):
                self.add_error(name, _("Только латинские буквы, цифры, точки, дефисы и подчёркивания."))
            data[name] = value
        return data


class CampaignForm(forms.ModelForm):
    class Meta:
        from news.models import Campaign

        model = Campaign
        fields = ([f"subject_{l}" for l in LANGS] + [f"body_{l}" for l in LANGS]
                  + [f"button_text_{l}" for l in LANGS] + ["button_url", "slug", "news"])
        widgets = {f"body_{l}": forms.Textarea(attrs={"rows": 7}) for l in LANGS}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for lang in ("en", "uk"):
            for name in ("subject", "body", "button_text"):
                self.fields[f"{name}_{lang}"].help_text = _("Пусто — подписчики с этим языком получат русский вариант.")

    def clean_button_url(self):
        url = self.cleaned_data["button_url"].strip()
        if url and not url.startswith(("/", "https://", "http://")):
            raise forms.ValidationError(_("Адрес на сайте (/catalog/…) или полная ссылка https://…"))
        return url

    def clean(self):
        data = super().clean()
        if data.get("button_text_ru") and not data.get("button_url"):
            self.add_error("button_url", _("Укажите, куда ведёт кнопка."))
        return data


class _StoredImage:
    """Сохранённая картинка для виджета выбора файла: имя и адрес."""

    def __init__(self, name):
        from django.core.files.storage import default_storage

        self.name, self.url = name, default_storage.url(name)

    def __str__(self):
        return self.name.rsplit("/", 1)[-1]


class SiteContentForm(forms.ModelForm):
    """Тексты и картинки, встроенные в шаблоны сайта. Список — в core/site_content.py."""

    MAX_IMAGE = 5 * 1024 * 1024
    # SVG не принимаем: в нём может быть скрипт
    EXTENSIONS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp", "GIF": "gif"}

    class Meta:
        from core.models import SiteContent

        model = SiteContent
        fields = []

    def __init__(self, *args, **kwargs):
        from core import site_content

        super().__init__(*args, **kwargs)
        self.groups = {}
        for group, texts in site_content.TEXTS.items():
            for key, default in texts.items():
                saved = self.instance.texts.get(key) or {}
                for lang in LANGS:
                    name = f"{key}_{lang}"
                    self.fields[name] = forms.CharField(
                        label=f"{group} · {default} ({lang.upper()})", required=False, max_length=400,
                        initial=saved.get(lang, ""),
                        help_text=_("Пусто — стандартный текст.") if lang == "ru"
                        else _("Пусто — русский вариант (или стандартный перевод)."))
                    self.groups[name] = group
        for key, (label, _default) in site_content.IMAGES.items():
            saved = self.instance.images.get(key)
            self.fields[key] = forms.ImageField(
                label=label, required=False, initial=_StoredImage(saved) if saved else None,
                help_text=_("PNG, JPG, WebP или GIF до 5 МБ. Пусто — стандартная картинка."))
            self.groups[key] = _("Картинки")

    def clean(self):
        from core import site_content

        data = super().clean()
        for key in site_content.IMAGES:
            image = data.get(key)
            if isinstance(image, UploadedFile):
                if image.size > self.MAX_IMAGE:
                    self.add_error(key, _("Картинка больше 5 МБ."))
                elif image.image.format not in self.EXTENSIONS:
                    self.add_error(key, _("Подходят PNG, JPG, WebP и GIF."))
        return data

    def save(self, commit=True):
        from django.core.files.storage import default_storage

        from core import site_content

        texts = {}
        for key in site_content.DEFAULTS:
            values = {lang: self.cleaned_data[f"{key}_{lang}"] for lang in LANGS if self.cleaned_data[f"{key}_{lang}"]}
            if values:
                texts[key] = values
        images, old = dict(self.instance.images), []
        for key in site_content.IMAGES:
            image = self.cleaned_data.get(key)
            if isinstance(image, UploadedFile):
                old.append(images.get(key))
                name = f"covers/site/{key}-{uuid.uuid4().hex[:8]}.{self.EXTENSIONS[image.image.format]}"
                images[key] = default_storage.save(name, image)
            elif image is False:  # отмечено «Очистить»
                old.append(images.pop(key, None))
        self.instance.texts, self.instance.images = texts, images
        self.instance.save()
        for name in filter(None, old):
            default_storage.delete(name)
        return self.instance
