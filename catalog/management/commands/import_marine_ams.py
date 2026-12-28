"""Лендинг Marine AMS (SCADA / AMS для судов) из материалов проекта Marine AMS.

    python manage.py import_marine_ams [--publish] [--update-texts] [--replace-screenshots]

Создаёт продукт «Marine AMS» с ценой по запросу (кнопка «Запросить предложение»), тексты лендинга на
трёх языках и галерею скриншотов (catalog/content/marine_ams). Повторный запуск безопасен: заполняет только
пустые поля и не дублирует скриншоты. Без --publish продукт остаётся черновиком — проверьте его в Панели.
Рекламные кадры: Панель → продукт → «Рекламные кадры» (рисуются из этих скриншотов).
"""
from pathlib import Path

from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from catalog.content.marine_ams import texts as T
from catalog.models import Product, ProductImage
from core.images import process_image, save_image

CONTENT = Path(T.__file__).resolve().parent

# поле продукта → словарь текстов {"": RU, "en": EN, "uk": UK}
LOCALIZED = {
    "short_description": T.SHORT, "description": T.DESCRIPTION, "badge": T.BADGE, "features": T.FEATURES,
    "highlights": T.HIGHLIGHTS, "comparison": T.COMPARISON, "faq": T.FAQ,
    "system_requirements": T.SYSTEM_REQUIREMENTS, "seo_title": T.SEO_TITLE, "seo_description": T.SEO_DESCRIPTION,
}


class Command(BaseCommand):
    help = "Создать лендинг Marine AMS: продукт с ценой по запросу, тексты ru/en/uk и скриншоты."

    def add_arguments(self, parser):
        parser.add_argument("--publish", action="store_true", help="сразу опубликовать продукт")
        parser.add_argument("--update-texts", action="store_true",
                            help="перезаписать тексты, даже если они уже изменены в Панели")
        parser.add_argument("--replace-screenshots", action="store_true",
                            help="удалить скриншоты продукта и загрузить заново")
        parser.add_argument("--images", default=str(CONTENT), help="папка со скриншотами (по умолчанию — из репозитория)")

    @transaction.atomic
    def handle(self, *args, publish=False, update_texts=False, replace_screenshots=False, images=None, **options):
        folder = Path(images)
        missing = [name for name, *_ in T.SCREENSHOTS if not (folder / name).is_file()]
        if missing:
            raise CommandError(f"Нет скриншотов в {folder}: {', '.join(missing)}")

        product, created = Product.objects.get_or_create(slug=T.SLUG, defaults={
            "kind": Product.Kind.SOFTWARE, "title": T.TITLE, "platform": Product.Platform.CROSS,
            "short_description": T.SHORT[""], "description": T.DESCRIPTION[""], "is_published": False})
        self.stdout.write(("+ создан продукт " if created else "= продукт уже есть: ") + product.title)

        changed = []
        fixed = {"genre": T.GENRE, "version": T.VERSION}
        for field, value in fixed.items():
            if update_texts or created or not getattr(product, field) or getattr(product, field) == "1.0":
                if getattr(product, field) != value:
                    setattr(product, field, value)
                    changed.append(field)
        for field, values in LOCALIZED.items():
            for lang, value in values.items():
                name = f"{field}_{lang}" if lang else field
                if (update_texts or created or not getattr(product, name)) and getattr(product, name) != value:
                    setattr(product, name, value)
                    changed.append(name)
        # Продажа под проект: без цены и онлайн-оплаты, запрос предложения
        sales = {"price_on_request": True, "pay_card": False, "pay_invoice": False, "corporate_orders": True}
        if created or update_texts:
            sales["platform"] = Product.Platform.CROSS
        for field, value in sales.items():
            if getattr(product, field) != value:
                setattr(product, field, value)
                changed.append(field)
        if publish and not product.is_published:
            product.is_published = True
            changed.append("is_published")
        product.full_clean(exclude=["cover", "file"])
        product.save()
        self.stdout.write(f"  поля: {len(changed)} обновлено" if changed else "  поля: без изменений")

        self._screenshots(product, folder, replace_screenshots)
        state = "опубликован" if product.is_published else "черновик — опубликуйте в Панели или запустите с --publish"
        self.stdout.write(self.style.SUCCESS(f"Готово: /catalog/{product.slug}/ ({state})."))

    def _screenshots(self, product, folder, replace):
        if replace:
            for image in product.images.all():
                image.delete()  # файлы удаляет сигнал post_delete
        if product.images.exists():
            self.stdout.write(f"= скриншоты уже есть: {product.images.count()}")
        else:
            for order, (name, caption, *_rest) in enumerate(T.SCREENSHOTS):
                with open(folder / name, "rb") as fh:
                    processed = process_image(ContentFile(fh.read(), name=name))
                save_image(ProductImage(product=product, order=order, caption=caption), processed)
            self.stdout.write(f"+ скриншоты: {len(T.SCREENSHOTS)}")
        if not product.cover:
            first = folder / T.SCREENSHOTS[0][0]
            with open(first, "rb") as fh:
                processed = process_image(ContentFile(fh.read(), name=first.name))
            product.cover.save("marine-ams.webp", processed.full, save=True)
            self.stdout.write("+ обложка: " + first.name)
