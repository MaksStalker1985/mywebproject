"""Черновики страниц под поисковые запросы для DiskForge (RU/EN/UK).

    python manage.py seo_drafts                  # разделы DiskForge — черновиками (не опубликованы)
    python manage.py seo_drafts --catalog-texts  # ещё и тексты разделов каталога, если они пустые

Тексты основаны только на том, что уже написано на странице DiskForge. Существующие разделы
(тот же адрес) не перезаписываются. Перед публикацией проверьте их в Панели → Продукты → 📚.
"""
from django.core.management.base import BaseCommand

PRODUCT = "diskforge"
G = "/{lang}/catalog/diskforge/guides/{slug}/"
P = "/{lang}/catalog/diskforge/"

TOPICS = [
    {
        "slug": "disk-imaging-and-cloning",
        "title": {"en": "Disk imaging and cloning software for Windows and Linux",
                  "ru": "Программа для создания образов и клонирования дисков",
                  "uk": "Програма для створення образів і клонування дисків"},
        "summary": {"en": "Create full, differential and incremental disk images or clone a drive directly to a new SSD with DiskForge.",
                    "ru": "Полные, дифференциальные и инкрементные образы дисков или прямое клонирование на новый SSD — в DiskForge.",
                    "uk": "Повні, диференційні та інкрементні образи дисків або пряме клонування на новий SSD — у DiskForge."},
        "body": {
            "en": """DiskForge combines two ways of protecting and moving your data: disk images and direct disk cloning.

## Disk and partition images
Create an image of a whole disk or a single partition. Choose a full, differential or incremental image, compress it to save space and protect it with a password.

## Disk to Disk cloning
Clone a drive directly to another one — for example, when you move your system to a new SSD. No intermediate image file is needed.

## One tool for both systems
The same application runs on Windows and Linux and has three interface languages. If the installed system does not start, use the [bootable USB recovery environment]({g_usb}).

Before relying on a backup, run [disk image verification]({g_verify}).""",
            "ru": """DiskForge объединяет два способа защитить и перенести данные: образы дисков и прямое клонирование.

## Образы дисков и разделов
Создайте образ всего диска или отдельного раздела. Выберите полный, дифференциальный или инкрементный образ, сожмите его и защитите паролем.

## Клонирование «диск в диск»
Клонируйте диск напрямую на другой — например, при переходе на новый SSD. Промежуточный файл образа не нужен.

## Одна программа для двух систем
Одно приложение для Windows и Linux, три языка интерфейса. Если установленная система не запускается, воспользуйтесь [загрузочной флешкой для восстановления]({g_usb}).

Прежде чем полагаться на резервную копию, выполните [проверку образа]({g_verify}).""",
            "uk": """DiskForge поєднує два способи захистити й перенести дані: образи дисків і пряме клонування.

## Образи дисків і розділів
Створіть образ усього диска або окремого розділу. Виберіть повний, диференційний чи інкрементний образ, стисніть його й захистіть паролем.

## Клонування «диск у диск»
Клонуйте диск напряму на інший — наприклад, під час переходу на новий SSD. Проміжний файл образу не потрібен.

## Одна програма для двох систем
Один застосунок для Windows і Linux, три мови інтерфейсу. Якщо встановлена система не запускається, скористайтеся [завантажувальною флешкою для відновлення]({g_usb}).

Перш ніж покладатися на резервну копію, виконайте [перевірку образу]({g_verify}).""",
        },
    },
    {
        "slug": "windows-disk-backup-and-restore",
        "title": {"en": "Windows disk backup and restore",
                  "ru": "Резервное копирование и восстановление дисков в Windows",
                  "uk": "Резервне копіювання та відновлення дисків у Windows"},
        "summary": {"en": "Back up Windows disks and partitions to compressed, password-protected images and restore them with DiskForge.",
                    "ru": "Резервные копии дисков и разделов Windows в сжатых образах с паролем и их восстановление — в DiskForge.",
                    "uk": "Резервні копії дисків і розділів Windows у стиснених образах із паролем та їх відновлення — у DiskForge."},
        "body": {
            "en": """DiskForge runs on Windows 10 version 1809 or later and Windows 11 (x64). Disk operations require administrator privileges.

## Back up
Save a disk or partition to an image: full for the first copy, then differential or incremental images to keep later changes. Images can be compressed and protected with a password. An external SSD over USB 3.x makes image creation faster.

## Restore
Restore the contents of an image back to a disk. If Windows itself does not start, boot from a [DiskForge USB drive]({g_usb}) and restore from there. Need only a few documents? [Recover individual files from an image]({g_files}) without a full restore.

Try the free demo on the [DiskForge page]({p}) before you buy.""",
            "ru": """DiskForge работает в Windows 10 версии 1809 и новее и в Windows 11 (x64). Для операций с дисками нужны права администратора.

## Резервная копия
Сохраните диск или раздел в образ: полный — для первой копии, затем дифференциальные или инкрементные — для последующих изменений. Образы можно сжимать и защищать паролем. С внешним SSD по USB 3.x образ создаётся быстрее.

## Восстановление
Восстановите содержимое образа на диск. Если Windows не запускается, загрузитесь с [флешки DiskForge]({g_usb}) и восстановите систему оттуда. Нужны лишь несколько документов? [Достаньте отдельные файлы из образа]({g_files}) без полного восстановления.

Бесплатная демо-версия — на [странице DiskForge]({p}).""",
            "uk": """DiskForge працює у Windows 10 версії 1809 і новіших та у Windows 11 (x64). Для операцій із дисками потрібні права адміністратора.

## Резервна копія
Збережіть диск або розділ в образ: повний — для першої копії, далі диференційні чи інкрементні — для наступних змін. Образи можна стискати й захищати паролем. Із зовнішнім SSD через USB 3.x образ створюється швидше.

## Відновлення
Відновіть вміст образу на диск. Якщо Windows не запускається, завантажтеся з [флешки DiskForge]({g_usb}) і відновіть систему звідти. Потрібні лише кілька документів? [Дістаньте окремі файли з образу]({g_files}) без повного відновлення.

Безкоштовна демоверсія — на [сторінці DiskForge]({p}).""",
        },
    },
    {
        "slug": "linux-disk-imaging",
        "title": {"en": "Linux disk imaging with DiskForge",
                  "ru": "Образы дисков в Linux с DiskForge",
                  "uk": "Образи дисків у Linux із DiskForge"},
        "summary": {"en": "DiskForge for Linux: disk and partition images, cloning and verification, available as a DEB package for Debian 13 (amd64).",
                    "ru": "DiskForge для Linux: образы дисков и разделов, клонирование и проверка; DEB-пакет для Debian 13 (amd64).",
                    "uk": "DiskForge для Linux: образи дисків і розділів, клонування й перевірка; DEB-пакет для Debian 13 (amd64)."},
        "body": {
            "en": """The Linux version of DiskForge is the same application as on Windows, with the same features and three interface languages.

## Requirements
- Debian 13, amd64, installed from a DEB package
- 2 GB of RAM, 4 GB preferred
- root privileges for disk operations
- Internet access to download updates and missing dependencies

## What you can do
Create full, differential and incremental images of disks and partitions, compress them and protect them with a password, [clone a disk directly]({g_clone}) and [verify an image]({g_verify}). For computers without a working system, use the [bootable USB environment]({g_usb}).

Download the Linux demo on the [DiskForge page]({p}).""",
            "ru": """Версия DiskForge для Linux — то же приложение, что и для Windows: те же возможности и три языка интерфейса.

## Требования
- Debian 13, amd64, установка из DEB-пакета
- 2 ГБ оперативной памяти, лучше 4 ГБ
- права root для операций с дисками
- интернет — для обновлений и недостающих зависимостей

## Что можно сделать
Создавать полные, дифференциальные и инкрементные образы дисков и разделов, сжимать их и защищать паролем, [клонировать диск напрямую]({g_clone}) и [проверять образ]({g_verify}). Для компьютера без рабочей системы — [загрузочная флешка]({g_usb}).

Демо-версия для Linux — на [странице DiskForge]({p}).""",
            "uk": """Версія DiskForge для Linux — той самий застосунок, що й для Windows: ті самі можливості й три мови інтерфейсу.

## Вимоги
- Debian 13, amd64, встановлення з DEB-пакета
- 2 ГБ оперативної пам’яті, краще 4 ГБ
- права root для операцій із дисками
- інтернет — для оновлень і відсутніх залежностей

## Що можна зробити
Створювати повні, диференційні та інкрементні образи дисків і розділів, стискати їх і захищати паролем, [клонувати диск напряму]({g_clone}) та [перевіряти образ]({g_verify}). Для комп’ютера без робочої системи — [завантажувальна флешка]({g_usb}).

Демоверсія для Linux — на [сторінці DiskForge]({p}).""",
        },
    },
    {
        "slug": "bootable-usb-recovery",
        "title": {"en": "Bootable USB recovery drive",
                  "ru": "Загрузочная флешка для восстановления",
                  "uk": "Завантажувальна флешка для відновлення"},
        "summary": {"en": "Boot DiskForge from USB when the system will not start: GUI, text TUI and Low RAM modes, UEFI and Legacy BIOS.",
                    "ru": "DiskForge с флешки, когда система не запускается: графический режим, текстовый TUI и Low RAM, UEFI и Legacy BIOS.",
                    "uk": "DiskForge із флешки, коли система не запускається: графічний режим, текстовий TUI та Low RAM, UEFI й Legacy BIOS."},
        "body": {
            "en": """If the installed operating system does not start, boot the computer from a DiskForge USB drive and work with disks without it.

## Three modes
- GUI — graphical interface, 1 GB of RAM (2 GB preferred), X64 or X32 image depending on the processor
- TUI — text interface, 512 MB of RAM (1 GB preferred)
- Low RAM — text mode only, a 32-bit image for older compatible x86 computers with 256–512 MB

The environment supports UEFI and Legacy BIOS. A USB drive of 8 GB or larger is recommended; backup images need extra space.

## What to do from USB
Restore a disk from an image, [clone a disk]({g_clone}) or [copy individual files from an image]({g_files}).

The full package with the bootable images is available on the [DiskForge page]({p}).""",
            "ru": """Если установленная система не запускается, загрузите компьютер с флешки DiskForge и работайте с дисками без неё.

## Три режима
- GUI — графический интерфейс, 1 ГБ памяти (лучше 2 ГБ), образ X64 или X32 в зависимости от процессора
- TUI — текстовый интерфейс, 512 МБ памяти (лучше 1 ГБ)
- Low RAM — только текстовый режим, 32-битный образ для старых совместимых x86-компьютеров с 256–512 МБ

Поддерживаются UEFI и Legacy BIOS. Рекомендуется флешка от 8 ГБ; для образов резервных копий нужно дополнительное место.

## Что можно сделать с флешки
Восстановить диск из образа, [клонировать диск]({g_clone}) или [скопировать отдельные файлы из образа]({g_files}).

Полный пакет с загрузочными образами — на [странице DiskForge]({p}).""",
            "uk": """Якщо встановлена система не запускається, завантажте комп’ютер із флешки DiskForge і працюйте з дисками без неї.

## Три режими
- GUI — графічний інтерфейс, 1 ГБ пам’яті (краще 2 ГБ), образ X64 або X32 залежно від процесора
- TUI — текстовий інтерфейс, 512 МБ пам’яті (краще 1 ГБ)
- Low RAM — лише текстовий режим, 32-бітний образ для старих сумісних x86-комп’ютерів із 256–512 МБ

Підтримуються UEFI та Legacy BIOS. Рекомендована флешка від 8 ГБ; для образів резервних копій потрібне додаткове місце.

## Що можна зробити з флешки
Відновити диск з образу, [клонувати диск]({g_clone}) або [скопіювати окремі файли з образу]({g_files}).

Повний пакет із завантажувальними образами — на [сторінці DiskForge]({p}).""",
        },
    },
    {
        "slug": "recover-files-from-disk-image",
        "title": {"en": "Recover files from a disk image",
                  "ru": "Как достать файлы из образа диска",
                  "uk": "Як дістати файли з образу диска"},
        "summary": {"en": "Mount a DiskForge image as a disk and copy the files you need without restoring the whole drive.",
                    "ru": "Подключите образ DiskForge как диск и скопируйте нужные файлы без восстановления всего диска.",
                    "uk": "Підключіть образ DiskForge як диск і скопіюйте потрібні файли без відновлення всього диска."},
        "body": {
            "en": """Often you need only a few files from a backup — a document, a folder of photos, a project. Restoring an entire disk for that takes time and overwrites current data.

## Mount the image
DiskForge mounts an image as a disk. Open it like a normal drive and copy only what you need. The rest of your system stays as it is.

## When it helps
- a file was deleted or overwritten after the backup was made
- you need an older version of a document
- the computer is new and you want selected files from the old disk image

Make sure the backup is readable with [disk image verification]({g_verify}). To protect new data, create images regularly with the [disk imaging and cloning software]({p}).""",
            "ru": """Часто из резервной копии нужны лишь несколько файлов — документ, папка с фото, проект. Восстанавливать ради них весь диск долго, и это перезапишет текущие данные.

## Подключите образ
DiskForge подключает образ как диск. Откройте его как обычный диск и скопируйте только нужное. Остальная система остаётся как есть.

## Когда это пригодится
- файл удалили или перезаписали после создания копии
- нужна более старая версия документа
- компьютер новый, а с образа старого диска нужны отдельные файлы

Убедитесь, что копия читается, с помощью [проверки образа]({g_verify}). Чтобы защищать новые данные, регулярно создавайте образы в [программе для создания образов и клонирования дисков]({p}).""",
            "uk": """Часто з резервної копії потрібні лише кілька файлів — документ, тека з фото, проєкт. Відновлювати заради них увесь диск довго, і це перезапише поточні дані.

## Підключіть образ
DiskForge підключає образ як диск. Відкрийте його як звичайний диск і скопіюйте лише потрібне. Решта системи залишається як є.

## Коли це знадобиться
- файл видалили або перезаписали після створення копії
- потрібна старіша версія документа
- комп’ютер новий, а з образу старого диска потрібні окремі файли

Переконайтеся, що копія читається, за допомогою [перевірки образу]({g_verify}). Щоб захищати нові дані, регулярно створюйте образи в [програмі для створення образів і клонування дисків]({p}).""",
        },
    },
    {
        "slug": "disk-image-verification",
        "title": {"en": "Disk image verification",
                  "ru": "Проверка образа резервной копии",
                  "uk": "Перевірка образу резервної копії"},
        "summary": {"en": "Check that a DiskForge backup image is readable and not damaged before you need it.",
                    "ru": "Убедитесь, что образ резервной копии DiskForge читается и не повреждён, — до того, как он понадобится.",
                    "uk": "Переконайтеся, що образ резервної копії DiskForge читається й не пошкоджений, — до того, як він знадобиться."},
        "body": {
            "en": """A backup is only useful if it can be read when something goes wrong. A damaged storage device or an interrupted copy can leave an image that cannot be restored.

## Verify after every backup
DiskForge checks that the image is readable and not damaged. Run the check after creating an image and again before an important restore, especially for images kept on external drives for a long time.

## Next steps
- restore a disk or [copy individual files from the image]({g_files})
- keep a [bootable USB recovery drive]({g_usb}) for the day the system does not start

Get started with the [disk imaging and cloning software]({p}) — the demo is free.""",
            "ru": """Резервная копия полезна, только если её можно прочитать, когда что-то случилось. Повреждённый носитель или прерванное копирование могут оставить образ, из которого ничего не восстановить.

## Проверяйте после каждой копии
DiskForge проверяет, что образ читается и не повреждён. Запускайте проверку после создания образа и ещё раз перед важным восстановлением — особенно для образов, которые долго хранятся на внешних дисках.

## Что дальше
- восстановить диск или [скопировать отдельные файлы из образа]({g_files})
- держать под рукой [загрузочную флешку для восстановления]({g_usb}) на случай, если система не запустится

Начните с [программы для создания образов и клонирования дисков]({p}) — демо-версия бесплатна.""",
            "uk": """Резервна копія корисна, лише якщо її можна прочитати, коли щось сталося. Пошкоджений носій або перерване копіювання можуть залишити образ, з якого нічого не відновити.

## Перевіряйте після кожної копії
DiskForge перевіряє, що образ читається й не пошкоджений. Запускайте перевірку після створення образу та ще раз перед важливим відновленням — особливо для образів, що довго зберігаються на зовнішніх дисках.

## Що далі
- відновити диск або [скопіювати окремі файли з образу]({g_files})
- мати під рукою [завантажувальну флешку для відновлення]({g_usb}) на випадок, якщо система не запуститься

Почніть із [програми для створення образів і клонування дисків]({p}) — демоверсія безкоштовна.""",
        },
    },
]

LINK_TEXT = {"en": "disk imaging and cloning software",
             "ru": "программа для создания образов и клонирования дисков",
             "uk": "програма для створення образів і клонування дисків"}

CATALOG = {
    "software": {
        "en": """## Software for disk backup and PC maintenance
TechVault software is written and supported by an independent developer. The main product is [DiskForge — disk imaging and cloning software]({p}) for Windows and Linux: images of disks and partitions, direct disk cloning, image verification, file recovery from images and a bootable USB environment for computers that no longer start.

## Who it is for
Home users who want a reliable backup before upgrading to a new SSD, and technicians who service different computers — DiskForge has a separate Technician edition with a portable license.

## How to choose
Download the free demo and check it on your hardware first. Compare editions and license terms on the [pricing page](/en/pricing/). Every product page lists system requirements, the current version and what changed in the latest release.""",
        "ru": """## Программы для резервного копирования и обслуживания ПК
Программы TechVault пишет и поддерживает независимый разработчик. Главная из них — [DiskForge, программа для создания образов и клонирования дисков]({p}) для Windows и Linux: образы дисков и разделов, прямое клонирование, проверка образов, извлечение файлов из образа и загрузочная флешка для компьютера, который не запускается.

## Для кого
Для домашних пользователей, которым нужна надёжная копия перед переходом на новый SSD, и для специалистов, обслуживающих разные компьютеры, — для них есть издание Technician с переносимой лицензией.

## Как выбрать
Скачайте бесплатную демо-версию и проверьте её на своём оборудовании. Издания и условия лицензий — на [странице цен](/ru/pricing/). На странице каждого продукта — системные требования, текущая версия и список изменений.""",
        "uk": """## Програми для резервного копіювання та обслуговування ПК
Програми TechVault пише й підтримує незалежний розробник. Головна з них — [DiskForge, програма для створення образів і клонування дисків]({p}) для Windows і Linux: образи дисків і розділів, пряме клонування, перевірка образів, видобування файлів з образу та завантажувальна флешка для комп’ютера, що не запускається.

## Для кого
Для домашніх користувачів, яким потрібна надійна копія перед переходом на новий SSD, і для фахівців, що обслуговують різні комп’ютери, — для них є видання Technician з переносною ліцензією.

## Як вибрати
Завантажте безкоштовну демоверсію й перевірте її на своєму обладнанні. Видання та умови ліцензій — на [сторінці цін](/uk/pricing/). На сторінці кожного продукту — системні вимоги, поточна версія та список змін.""",
    },
}


class Command(BaseCommand):
    help = "Черновики разделов DiskForge под поисковые запросы (и, по желанию, тексты каталога)."

    def add_arguments(self, parser):
        parser.add_argument("--catalog-texts", action="store_true",
                            help="Заполнить пустой текст раздела «Программы» (сразу виден на сайте).")

    def handle(self, *args, catalog_texts=False, **options):
        from catalog.models import Product, ProductTopic
        from core.models import CatalogTexts

        product = Product.objects.filter(slug=PRODUCT).first()
        if product is None:
            self.stdout.write(self.style.WARNING(f"Продукт «{PRODUCT}» не найден — разделы не созданы."))
        else:
            created = 0
            for order, t in enumerate(TOPICS, 1):
                if ProductTopic.objects.filter(product=product, slug=t["slug"]).exists():
                    continue
                fields = {"product": product, "slug": t["slug"], "order": order * 10, "is_published": False}
                for lang in ("ru", "en", "uk"):
                    sfx = "" if lang == "ru" else f"_{lang}"
                    links = {f"g_{k}": G.format(lang=lang, slug=s) for k, s in (
                        ("usb", "bootable-usb-recovery"), ("verify", "disk-image-verification"),
                        ("files", "recover-files-from-disk-image"), ("clone", "disk-imaging-and-cloning"))}
                    fields[f"title{sfx}"] = t["title"][lang]
                    fields[f"summary{sfx}"] = t["summary"][lang]
                    fields[f"body{sfx}"] = t["body"][lang].format(p=P.format(lang=lang), **links)
                    fields[f"link_text{sfx}"] = LINK_TEXT[lang]
                ProductTopic.objects.create(**fields)
                created += 1
            self.stdout.write(self.style.SUCCESS(
                f"Черновиков разделов DiskForge создано: {created}. Проверьте и опубликуйте их в Панели → Продукты → 📚."))

        if catalog_texts:
            texts = CatalogTexts.load()
            changed = False
            for name, langs in CATALOG.items():
                for lang, text in langs.items():
                    field = name if lang == "ru" else f"{name}_{lang}"
                    if not getattr(texts, field).strip():
                        setattr(texts, field, text.format(p=P.format(lang=lang)))
                        changed = True
            if changed:
                texts.save()
            self.stdout.write(self.style.SUCCESS(
                "Тексты каталога заполнены." if changed else "Тексты каталога уже заданы — не изменены."))
