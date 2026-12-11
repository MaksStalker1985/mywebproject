"""Метка и главные возможности для карточек на главной у продуктов, которые уже есть на сайте
(DiskForge и MarineWorld). Заполняются только пустые поля: тексты из Панели не перезаписываются.
Тексты составлены по описаниям продуктов на techvault.tech."""
from django.db import migrations

TEXTS = {
    "diskforge": {
        "badge": "Профессиональная программа",
        "badge_en": "Professional Software",
        "badge_uk": "Професійна програма",
        "features": "Образы дисков и разделов: полные, разностные, инкрементные\n"
                    "Клонирование Disk to Disk — например, переход на новый SSD\n"
                    "Сжатие, пароль и проверка целостности образов\n"
                    "Извлечение отдельных файлов без полного восстановления\n"
                    "Загрузочная флешка: GUI, TUI и режим Low RAM",
        "features_en": "Full, differential and incremental disk and partition images\n"
                       "Disk to Disk cloning — e.g. moving to a new SSD\n"
                       "Compression, password protection and integrity checks\n"
                       "Recover individual files without a full restore\n"
                       "Bootable USB: GUI, TUI and Low RAM mode",
        "features_uk": "Образи дисків і розділів: повні, різницеві, інкрементні\n"
                       "Клонування Disk to Disk — наприклад, перехід на новий SSD\n"
                       "Стиснення, пароль і перевірка цілісності образів\n"
                       "Видобування окремих файлів без повного відновлення\n"
                       "Завантажувальна флешка: GUI, TUI і режим Low RAM",
    },
    "marineworld": {
        "badge": "Симулятор · открытый мир",
        "badge_en": "Simulation Game",
        "badge_uk": "Симулятор · відкритий світ",
        "features": "Конструктор кораблей прямо в игре\n"
                    "Открытый морской мир для исследования\n"
                    "Бесплатная альфа-версия — ранний доступ",
        "features_en": "Build your own vessels with the in-game constructor\n"
                       "Open maritime world to explore\n"
                       "Free alpha version — early access",
        "features_uk": "Конструктор кораблів просто в грі\n"
                       "Відкритий морський світ для дослідження\n"
                       "Безкоштовна альфа-версія — ранній доступ",
    },
}


def fill(apps, schema_editor):
    Product = apps.get_model("catalog", "Product")
    for slug, texts in TEXTS.items():
        product = Product.objects.filter(slug=slug).first()
        if product is None:
            continue
        changed = [name for name, value in texts.items() if not getattr(product, name).strip()]
        for name in changed:
            setattr(product, name, texts[name])
        if changed:
            product.save(update_fields=changed)


class Migration(migrations.Migration):
    dependencies = [("catalog", "0014_redesign_fields")]

    operations = [migrations.RunPython(fill, migrations.RunPython.noop)]
