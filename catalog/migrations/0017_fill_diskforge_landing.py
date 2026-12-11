"""Блоки возможностей, сравнение редакций и вопросы-ответы для страницы DiskForge.
Тексты составлены по описанию, лицензии и системным требованиям DiskForge на techvault.tech.
Заполняются только пустые поля — то, что уже вписано в Панели, не меняется."""
from django.db import migrations

TEXTS = {
    "highlights": (
        "Образы дисков и разделов — полные, разностные и инкрементные образы со сжатием и паролем\n"
        "Disk to Disk — клонирование накопителя напрямую, например при переходе на новый SSD\n"
        "Проверка образов — убедитесь, что резервная копия читается и не повреждена\n"
        "Отдельные файлы — подключите образ как диск и скопируйте нужное без полного восстановления\n"
        "Загрузочная флешка — работа без установленной системы: GUI, TUI и режим Low RAM, UEFI и Legacy BIOS\n"
        "Windows и Linux — одно приложение для двух систем и три языка интерфейса"
    ),
    "highlights_en": (
        "Disk & partition images — full, differential and incremental images with compression and password\n"
        "Disk to Disk — clone a drive directly, e.g. when moving to a new SSD\n"
        "Image verification — make sure your backup is readable and not damaged\n"
        "Individual files — mount an image as a disk and copy what you need without a full restore\n"
        "Bootable USB — work without an installed system: GUI, TUI and Low RAM mode, UEFI and Legacy BIOS\n"
        "Windows and Linux — one application for both systems, three interface languages"
    ),
    "highlights_uk": (
        "Образи дисків і розділів — повні, різницеві та інкрементні образи зі стисненням і паролем\n"
        "Disk to Disk — клонування накопичувача напряму, наприклад під час переходу на новий SSD\n"
        "Перевірка образів — переконайтеся, що резервна копія читається й не пошкоджена\n"
        "Окремі файли — підключіть образ як диск і скопіюйте потрібне без повного відновлення\n"
        "Завантажувальна флешка — робота без встановленої системи: GUI, TUI і режим Low RAM, UEFI та Legacy BIOS\n"
        "Windows і Linux — одна програма для двох систем і три мови інтерфейсу"
    ),
    "comparison": (
        "Редакция | Personal | Technician\n"
        "Все функции DiskForge | + | +\n"
        "Компьютеры | Один, по коду оборудования | Переносная, разные компьютеры\n"
        "Для кого | Частное использование | Специалисты по обслуживанию ПК\n"
        "Работает офлайн | + | +\n"
        "Без срока действия | + | +"
    ),
    "comparison_en": (
        "Edition | Personal | Technician\n"
        "All DiskForge features | + | +\n"
        "Computers | One, by hardware code | Portable, different computers\n"
        "Intended for | Individual use | PC service professionals\n"
        "Works offline | + | +\n"
        "No expiry date | + | +"
    ),
    "comparison_uk": (
        "Редакція | Personal | Technician\n"
        "Усі функції DiskForge | + | +\n"
        "Комп'ютери | Один, за кодом обладнання | Переносна, різні комп'ютери\n"
        "Для кого | Приватне використання | Фахівці з обслуговування ПК\n"
        "Працює офлайн | + | +\n"
        "Без строку дії | + | +"
    ),
    "faq": (
        "Чем демо-версия отличается от лицензии?\n"
        "Демо-версия работает 14 дней. Купленная лицензия работает офлайн и не ограничена сроком демо.\n\n"
        "Какую лицензию выбрать?\n"
        "Personal — для своего компьютера, привязывается по коду оборудования из программы. "
        "Technician — переносная, для специалистов, которые обслуживают разные компьютеры.\n\n"
        "Что делать, если система не запускается?\n"
        "Загрузитесь с флешки DiskForge и восстановите образ: доступны графический интерфейс GUI, "
        "текстовый TUI и режим Low RAM для компьютеров с небольшим объёмом памяти.\n\n"
        "Какие системы поддерживаются?\n"
        "Windows 10 версии 1809 и новее, Windows 11 (x64) и Debian 13 (amd64, пакет DEB).\n\n"
        "Нужен ли интернет?\n"
        "Только для скачивания обновлений и недостающих зависимостей Linux. Лицензия работает офлайн."
    ),
    "faq_en": (
        "How does the demo differ from the license?\n"
        "The demo works for 14 days. A purchased license works offline and has no demo time limit.\n\n"
        "Which license should I choose?\n"
        "Personal — for your own computer, tied to the hardware code shown in the application. "
        "Technician — portable, for professionals who service different computers.\n\n"
        "What if my system won't start?\n"
        "Boot from a DiskForge USB drive and restore an image: the graphical GUI, the text-based TUI "
        "and a Low RAM mode for computers with limited memory are available.\n\n"
        "Which systems are supported?\n"
        "Windows 10 version 1809 or later, Windows 11 (x64) and Debian 13 (amd64, DEB package).\n\n"
        "Do I need internet access?\n"
        "Only to download updates and missing Linux dependencies. The license works offline."
    ),
    "faq_uk": (
        "Чим демоверсія відрізняється від ліцензії?\n"
        "Демоверсія працює 14 днів. Придбана ліцензія працює офлайн і не обмежена строком демо.\n\n"
        "Яку ліцензію обрати?\n"
        "Personal — для власного комп'ютера, прив'язується за кодом обладнання з програми. "
        "Technician — переносна, для фахівців, які обслуговують різні комп'ютери.\n\n"
        "Що робити, якщо система не запускається?\n"
        "Завантажтеся з флешки DiskForge і відновіть образ: доступні графічний інтерфейс GUI, "
        "текстовий TUI і режим Low RAM для комп'ютерів з невеликим обсягом пам'яті.\n\n"
        "Які системи підтримуються?\n"
        "Windows 10 версії 1809 і новіші, Windows 11 (x64) і Debian 13 (amd64, пакет DEB).\n\n"
        "Чи потрібен інтернет?\n"
        "Лише для завантаження оновлень і відсутніх залежностей Linux. Ліцензія працює офлайн."
    ),
}


def fill(apps, schema_editor):
    Product = apps.get_model("catalog", "Product")
    product = Product.objects.filter(slug="diskforge").first()
    if product is None:
        return
    changed = [name for name in TEXTS if not getattr(product, name).strip()]
    for name in changed:
        setattr(product, name, TEXTS[name])
    if changed:
        product.save(update_fields=changed)


class Migration(migrations.Migration):
    dependencies = [("catalog", "0016_product_landing")]

    operations = [migrations.RunPython(fill, migrations.RunPython.noop)]
