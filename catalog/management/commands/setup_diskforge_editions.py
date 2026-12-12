"""Издания DiskForge: Personal, Technician, Company (цена за место), Corporate (по запросу).

    python manage.py setup_diskforge_editions [--product <slug>]

Создаёт группу «DiskForge», бессрочный срок, типы подписки и издания продукта. Повторный запуск
ничего не ломает: существующие записи не дублируются, заданные в Панели цены и тексты не меняются.
Цены задаются в Панели («Издания и цены»); пока цены нет, издание показывается «по запросу».
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from catalog.models import LicenseTerm, Product, ProductEdition, SubscriptionGroup, SubscriptionType

# (имя, для кого RU / EN / UK, компьютеров на лицензию, вид лицензии DiskForge, цена за место)
EDITIONS = [
    ("Personal", ("Для одного компьютера: лицензия привязана к коду оборудования",
                  "For one computer: the license is bound to its hardware code",
                  "Для одного комп'ютера: ліцензія прив'язана до коду обладнання"), 1, "personal", False),
    ("Technician", ("Для специалиста: без привязки к одному компьютеру",
                    "For a technician: not bound to a single computer",
                    "Для фахівця: без прив'язки до одного комп'ютера"), None, "technician", False),
    ("Company", ("Лицензии Technician для сотрудников компании — цена за место",
                 "Technician licenses for company staff — price per seat",
                 "Ліцензії Technician для співробітників компанії — ціна за місце"), None, "technician", True),
    ("Corporate", ("Индивидуальные условия для организаций — цена по запросу",
                   "Custom terms for organizations — price on request",
                   "Індивідуальні умови для організацій — ціна за запитом"), None, "technician", False),
]


class Command(BaseCommand):
    help = "Создать издания DiskForge: Personal, Technician, Company (за место), Corporate (по запросу)."

    def add_arguments(self, parser):
        parser.add_argument("--product", help="slug продукта (по умолчанию — продукт с DiskForge в названии)")

    @transaction.atomic
    def handle(self, *args, product=None, **options):
        product = self._product(product)
        group, _ = SubscriptionGroup.objects.get_or_create(
            name="DiskForge", defaults={"name_en": "DiskForge", "name_uk": "DiskForge"})
        term = LicenseTerm.objects.filter(period="", auto_renew=False).order_by("order", "pk").first()
        if term is None:
            term = LicenseTerm.objects.create(name="Бессрочно", name_en="Perpetual", name_uk="Безстрокова", period="")
        for order, (name, (ru, en, uk), devices, df_kind, per_unit) in enumerate(EDITIONS, start=1):
            stype, made = SubscriptionType.objects.get_or_create(
                name=name, group=group,
                defaults={"name_en": name, "name_uk": name, "description": ru, "description_en": en,
                          "description_uk": uk, "term": term, "devices": devices, "order": order * 10})
            self._say(made, f"тип подписки {name}")
            edition = product.editions.filter(subscription_type=stype).first()
            if edition is None:
                edition = ProductEdition.objects.create(
                    product=product, subscription_type=stype, order=order * 10, per_unit=per_unit,
                    diskforge_edition=df_kind, is_default=name == "Technician")
                self._say(True, f"издание {name}")
            else:
                changed = [f for f, v in (("per_unit", per_unit), ("diskforge_edition", df_kind))
                           if getattr(edition, f) != v]
                for f in changed:
                    setattr(edition, f, dict(per_unit=per_unit, diskforge_edition=df_kind)[f])
                if changed:
                    edition.save(update_fields=changed)
                self._say(False, f"издание {name}" + (f" (обновлено: {', '.join(changed)})" if changed else ""))
        product.sync_edition_price()
        self.stdout.write(self.style.SUCCESS(
            f"Готово: {product.title}. Цены укажите в Панели → продукт → «Издания и цены»; "
            "у Corporate цену не указывайте — будет «Запросить предложение»."))

    def _product(self, slug):
        if slug:
            product = Product.objects.filter(slug=slug).first()
        else:
            found = list(Product.objects.filter(title__icontains="DiskForge").exclude(title__icontains="demo")[:2])
            if len(found) > 1:
                raise CommandError("Найдено несколько продуктов DiskForge — укажите --product <slug>.")
            product = found[0] if found else None
        if product is None:
            raise CommandError("Продукт DiskForge не найден — укажите --product <slug>.")
        return product

    def _say(self, created, what):
        self.stdout.write(("+ создано: " if created else "= уже есть: ") + what)
