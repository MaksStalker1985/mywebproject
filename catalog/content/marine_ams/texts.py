"""Тексты лендинга Marine AMS (ru / en / uk). Источник — README проекта Marine AMS (D:\\Scada):
только то, что там описано; цен, сроков и одобрений класса здесь нет."""

TITLE = "Marine AMS"
SLUG = "marine-ams"
VERSION = "1.0.0"
GENRE = "SCADA / AMS"

SHORT = {
    "": "SCADA и система аварийно-предупредительной сигнализации для судов: Modbus, Siemens S7, NMEA 0183, "
        "резервированные станции и сети A/B, инженерная программа AMS Studio.",
    "en": "SCADA and alarm monitoring and control system for ships: Modbus, Siemens S7, NMEA 0183, "
          "redundant workstations and A/B networks, AMS Studio engineering tool.",
    "uk": "SCADA та система аварійно-попереджувальної сигналізації для суден: Modbus, Siemens S7, NMEA 0183, "
          "резервовані станції та мережі A/B, інженерна програма AMS Studio.",
}

BADGE = {"": "Для судов", "en": "Marine", "uk": "Для суден"}

DESCRIPTION = {
    "": """Marine AMS — программная платформа SCADA и система аварийно-предупредительной сигнализации (Alarm Monitoring and Control System) для судов. Она отображает и передаёт сигналы контроллеров и навигационных приборов, ведёт журнал и управляет оборудованием машинного отделения.

## Контроллеры — основная система
ПЛК выполняют ввод-вывод, логику управления и защиты и работают независимо от ПК. Рабочие станции AMS получают от контроллеров состояние и передают им команды и уставки; работоспособность ПЛК контролируется по счётчику жизни (heartbeat), а ПЛК — по watchdog станции.

## Резервирование
- Не менее двух рабочих станций роли Engine, у каждой — свой узел сервера и полный журнал
- Отказ любого ПК не приводит к потере контроля: HMI и выходы (ревун, общая авария, вызов механиков) переключаются автоматически
- Две сети A и B: переход на резервную сеть после первого тайм-аута, без аварии связи и потери данных

## Роли рабочих станций
Engine (ЦПУ), Cargo, Navigation, Conning (мостик) и Chief: у каждой роли свои группы аварий и страницы, данные между ролями передаются только через link-тэги, квитирует только роль-владелец.

## Поставка
- Marine AMS (runtime) — устанавливается на рабочие станции судна: лаунчер, сервер и операторская станция HMI
- AMS Studio — инженерное ПО наладчика: редактор мнемосхем, библиотека элементов, мастер электросистемы, устройства, теги и аварии, развёртывание на сервер по сети
- Windows и Linux (киоск вместо рабочего стола), сервисное меню по F4 при загрузке

Это программная платформа, а не изделие с одобрением типа: для применения под надзором классификационного общества нужны одобренное аппаратное исполнение, испытания (FAT/SAT) и процедуры по требованиям класса.""",
    "en": """Marine AMS is a SCADA software platform and Alarm Monitoring and Control System for ships. It displays and transmits signals from controllers and navigation instruments, keeps an event log and controls engine-room equipment.

## Controllers are the primary system
PLCs handle I/O, control and protection logic and run independently of the PCs. AMS workstations receive the state from the controllers and send them commands and setpoints; each PLC is supervised by its heartbeat counter, and the PLC supervises the workstation through a watchdog.

## Redundancy
- At least two Engine workstations, each with its own server node and full event log
- Failure of any PC does not mean loss of control: HMI and outputs (horn, common alarm, engineer call) switch over automatically
- Two networks, A and B: switch to the standby network after the first timeout, without a communication alarm or data loss

## Workstation roles
Engine (ECR), Cargo, Navigation, Conning (bridge) and Chief: each role has its own alarm groups and pages, data passes between roles only through link tags, and only the owning role acknowledges.

## Delivery
- Marine AMS (runtime) — installed on the ship's workstations: launcher, server and HMI operator station
- AMS Studio — commissioning engineer's software: mimic editor, element library, electrical system wizard, devices, tags and alarms, deployment to the server over the network
- Windows and Linux (kiosk instead of a desktop), service menu with F4 at boot

This is a software platform, not a type-approved product: use under classification society supervision requires type-approved hardware, testing (FAT/SAT) and procedures according to class requirements.""",
    "uk": """Marine AMS — програмна платформа SCADA та система аварійно-попереджувальної сигналізації (Alarm Monitoring and Control System) для суден. Вона відображає й передає сигнали контролерів і навігаційних приладів, веде журнал і керує обладнанням машинного відділення.

## Контролери — основна система
ПЛК виконують введення-виведення, логіку керування та захисту й працюють незалежно від ПК. Робочі станції AMS отримують від контролерів стан і передають їм команди та уставки; працездатність ПЛК контролюється за лічильником життя (heartbeat), а ПЛК — за watchdog станції.

## Резервування
- Щонайменше дві робочі станції ролі Engine, у кожної — свій вузол сервера та повний журнал
- Відмова будь-якого ПК не призводить до втрати контролю: HMI та виходи (ревун, загальна аварія, виклик механіків) перемикаються автоматично
- Дві мережі A і B: перехід на резервну мережу після першого тайм-ауту, без аварії зв'язку та втрати даних

## Ролі робочих станцій
Engine (ЦПК), Cargo, Navigation, Conning (місток) і Chief: у кожної ролі свої групи аварій і сторінки, дані між ролями передаються лише через link-теги, квитує лише роль-власник.

## Постачання
- Marine AMS (runtime) — встановлюється на робочі станції судна: лаунчер, сервер і операторська станція HMI
- AMS Studio — інженерне ПЗ налагоджувальника: редактор мнемосхем, бібліотека елементів, майстер електросистеми, пристрої, теги та аварії, розгортання на сервер мережею
- Windows і Linux (кіоск замість робочого столу), сервісне меню за F4 під час завантаження

Це програмна платформа, а не виріб зі схваленням типу: для застосування під наглядом класифікаційного товариства потрібні схвалене апаратне виконання, випробування (FAT/SAT) і процедури за вимогами класу.""",
}

FEATURES = {
    "": "Modbus TCP/RTU, Siemens S7-1200/1500 и NMEA 0183\nНе менее двух резервированных рабочих станций\nДве сети A/B с автоматическим переключением\nAMS Studio: мнемосхемы, теги, аварии, мастер ГРЩ",
    "en": "Modbus TCP/RTU, Siemens S7-1200/1500 and NMEA 0183\nAt least two redundant workstations\nTwo A/B networks with automatic switchover\nAMS Studio: mimics, tags, alarms, switchboard wizard",
    "uk": "Modbus TCP/RTU, Siemens S7-1200/1500 і NMEA 0183\nЩонайменше дві резервовані робочі станції\nДві мережі A/B з автоматичним перемиканням\nAMS Studio: мнемосхеми, теги, аварії, майстер ГРЩ",
}

HIGHLIGHTS = {
    "": "\n".join([
        "Аварийная сигнализация по IMO A.1021(26) — приоритеты emergency / alarm / warning / caution, мигание неквитированных, отдельные SILENCE (F11) и ACK (F12), постоянная строка аварий",
        "Резервированные станции — не менее двух станций Engine со своими узлами сервера; при отказе ПК HMI и выходы переключаются сами",
        "Две сети A / B — переход на резервную сеть после первого тайм-аута без потери данных, контроль резервного пути и сетевых карт",
        "Протоколы — Modbus TCP / RTU, Siemens S7-1200 / S7-1500 без дополнительных библиотек, NMEA 0183 по UDP, вычисляемые теги",
        "Управление оборудованием — насосы, генераторы, клапаны: дистанционный пуск, авто старт / стоп по параметрам, группы duty / standby с changeover",
        "Вахта UMS — передача вахты на мостик, вызов дежурного механика и эскалация во все каюты (SOLAS II-1/51)",
        "AMS Studio — редактор мнемосхем, библиотека элементов и мастер главного распределительного щита",
        "Журнал и кибербезопасность — SQLite-журнал с экспортом CSV, 4 уровня доступа, аудит с цепочкой SHA-256, TLS wss://",
        "Windows и Linux — режим киоска, автозапуск и сервисное меню по F4 при загрузке",
    ]),
    "en": "\n".join([
        "Alarm system to IMO A.1021(26) — emergency / alarm / warning / caution priorities, flashing unacknowledged alarms, separate SILENCE (F11) and ACK (F12), permanent alarm line",
        "Redundant workstations — at least two Engine stations with their own server nodes; if a PC fails, HMI and outputs switch over by themselves",
        "Two networks A / B — switch to the standby network after the first timeout without data loss, supervision of the standby path and network adapters",
        "Protocols — Modbus TCP / RTU, Siemens S7-1200 / S7-1500 without extra libraries, NMEA 0183 over UDP, calculated tags",
        "Equipment control — pumps, generators, valves: remote start, auto start / stop by parameters, duty / standby groups with changeover",
        "UMS watch — watch handover to the bridge, duty engineer call and escalation to all cabins (SOLAS II-1/51)",
        "AMS Studio — mimic editor, element library and main switchboard wizard",
        "Event log and cyber security — SQLite log with CSV export, 4 access levels, audit with SHA-256 chain, TLS wss://",
        "Windows and Linux — kiosk mode, autostart and service menu with F4 at boot",
    ]),
    "uk": "\n".join([
        "Аварійна сигналізація за IMO A.1021(26) — пріоритети emergency / alarm / warning / caution, блимання неквитованих, окремі SILENCE (F11) і ACK (F12), постійний рядок аварій",
        "Резервовані станції — щонайменше дві станції Engine зі своїми вузлами сервера; у разі відмови ПК HMI та виходи перемикаються самі",
        "Дві мережі A / B — перехід на резервну мережу після першого тайм-ауту без втрати даних, контроль резервного шляху та мережевих карт",
        "Протоколи — Modbus TCP / RTU, Siemens S7-1200 / S7-1500 без додаткових бібліотек, NMEA 0183 через UDP, обчислювані теги",
        "Керування обладнанням — насоси, генератори, клапани: дистанційний пуск, авто старт / стоп за параметрами, групи duty / standby з changeover",
        "Вахта UMS — передача вахти на місток, виклик чергового механіка та ескалація в усі каюти (SOLAS II-1/51)",
        "AMS Studio — редактор мнемосхем, бібліотека елементів і майстер головного розподільного щита",
        "Журнал і кібербезпека — SQLite-журнал з експортом CSV, 4 рівні доступу, аудит із ланцюжком SHA-256, TLS wss://",
        "Windows і Linux — режим кіоску, автозапуск і сервісне меню за F4 під час завантаження",
    ]),
}

COMPARISON = {
    "": "\n".join([
        "Состав | Marine AMS (на судне) | AMS Studio (наладчик)",
        "Где работает | Рабочие станции AMS: ЦПУ, мостик, каюты | Ноутбук наладчика / интегратора",
        "Опрос устройств, аварии, журнал | + | -",
        "Операторская станция HMI | + | -",
        "Редактор мнемосхем и библиотека элементов | - | +",
        "Устройства, теги и аварии | Каналы и теги — с правами инженера | +",
        "Развёртывание конфигурации на сервер | - | По сети",
        "Windows и Linux | + | +",
    ]),
    "en": "\n".join([
        "Components | Marine AMS (on board) | AMS Studio (commissioning)",
        "Runs on | AMS workstations: ECR, bridge, cabins | Commissioning engineer's laptop",
        "Device polling, alarms, event log | + | -",
        "HMI operator station | + | -",
        "Mimic editor and element library | - | +",
        "Devices, tags and alarms | Channels and tags — engineer rights | +",
        "Deploying the configuration to the server | - | Over the network",
        "Windows and Linux | + | +",
    ]),
    "uk": "\n".join([
        "Склад | Marine AMS (на судні) | AMS Studio (налагоджувальник)",
        "Де працює | Робочі станції AMS: ЦПК, місток, каюти | Ноутбук налагоджувальника / інтегратора",
        "Опитування пристроїв, аварії, журнал | + | -",
        "Операторська станція HMI | + | -",
        "Редактор мнемосхем і бібліотека елементів | - | +",
        "Пристрої, теги та аварії | Канали й теги — з правами інженера | +",
        "Розгортання конфігурації на сервер | - | Мережею",
        "Windows і Linux | + | +",
    ]),
}

FAQ = {
    "": """Как купить Marine AMS?
Система поставляется под проект судна. Нажмите «Запросить предложение» и опишите судно, число рабочих станций и контроллеры — мы подготовим коммерческое предложение.

Какие контроллеры и приборы поддерживаются?
Modbus TCP и Modbus RTU, Siemens S7-1200 / S7-1500 (S7comm, без дополнительных библиотек и лицензий), навигационные приборы по NMEA 0183 через UDP. Также поддерживаются вычисляемые и внутренние теги.

Сколько нужно рабочих станций?
Не менее двух станций роли Engine с правом квитирования и управления — иначе конфигурация не проходит проверку. Число станций не ограничено; роли Cargo, Navigation, Conning и Chief добавляются по проекту.

Что будет при отказе компьютера или сети?
Каждая станция работает со своим узлом сервера. При отказе ПК вторая станция полностью работоспособна, HMI и выходы переключаются автоматически. При отказе сети A связь продолжается по сети B, а авария сообщает о потере резервирования.

Входит ли AMS Studio в судовую установку?
Нет. AMS Studio — отдельная инженерная программа для наладчика: в ней создаются мнемосхемы и конфигурация, которые затем развёртываются на сервер по сети.

Есть ли одобрение классификационного общества?
Marine AMS — программная платформа, а не изделие с одобрением типа. Для применения под надзором класса нужны одобренное аппаратное исполнение и испытания, резервированное питание и сеть, документированные испытания FAT/SAT и процедуры управления ПО по IACS UR E22.""",
    "en": """How do I buy Marine AMS?
The system is supplied per ship project. Click "Request a quote" and describe the ship, the number of workstations and the controllers — we will prepare a commercial offer.

Which controllers and instruments are supported?
Modbus TCP and Modbus RTU, Siemens S7-1200 / S7-1500 (S7comm, without extra libraries or licenses), navigation instruments via NMEA 0183 over UDP. Calculated and internal tags are supported too.

How many workstations are needed?
At least two Engine workstations with acknowledge and control rights — otherwise the configuration fails validation. The number of workstations is not limited; Cargo, Navigation, Conning and Chief roles are added per project.

What happens if a computer or network fails?
Each workstation runs its own server node. If a PC fails, the second workstation remains fully operational, and HMI and outputs switch over automatically. If network A fails, communication continues over network B and an alarm reports the loss of redundancy.

Is AMS Studio part of the on-board installation?
No. AMS Studio is a separate engineering program for the commissioning engineer: mimics and configuration are created there and then deployed to the server over the network.

Is it approved by a classification society?
Marine AMS is a software platform, not a type-approved product. Use under class supervision requires type-approved hardware and testing, redundant power and network, documented FAT/SAT testing and software management procedures to IACS UR E22.""",
    "uk": """Як купити Marine AMS?
Система постачається під проєкт судна. Натисніть «Запросити пропозицію» та опишіть судно, кількість робочих станцій і контролери — ми підготуємо комерційну пропозицію.

Які контролери та прилади підтримуються?
Modbus TCP і Modbus RTU, Siemens S7-1200 / S7-1500 (S7comm, без додаткових бібліотек і ліцензій), навігаційні прилади за NMEA 0183 через UDP. Також підтримуються обчислювані та внутрішні теги.

Скільки потрібно робочих станцій?
Щонайменше дві станції ролі Engine з правом квитування та керування — інакше конфігурація не проходить перевірку. Кількість станцій не обмежена; ролі Cargo, Navigation, Conning і Chief додаються за проєктом.

Що буде в разі відмови комп'ютера чи мережі?
Кожна станція працює зі своїм вузлом сервера. У разі відмови ПК друга станція повністю працездатна, HMI та виходи перемикаються автоматично. У разі відмови мережі A зв'язок триває мережею B, а аварія повідомляє про втрату резервування.

Чи входить AMS Studio до суднової установки?
Ні. AMS Studio — окрема інженерна програма для налагоджувальника: у ній створюються мнемосхеми та конфігурація, які потім розгортаються на сервер мережею.

Чи є схвалення класифікаційного товариства?
Marine AMS — програмна платформа, а не виріб зі схваленням типу. Для застосування під наглядом класу потрібні схвалене апаратне виконання та випробування, резервоване живлення й мережа, документовані випробування FAT/SAT і процедури керування ПЗ за IACS UR E22.""",
}

SYSTEM_REQUIREMENTS = {
    "": "Windows или Linux x86_64 на каждой рабочей станции\nДве сетевые карты на станцию для сетей A и B\nКонтроллеры с Modbus TCP / RTU или Siemens S7-1200 / S7-1500\nAMS Studio — отдельный ноутбук наладчика (Windows или Linux)",
    "en": "Windows or Linux x86_64 on each workstation\nTwo network adapters per workstation for networks A and B\nControllers with Modbus TCP / RTU or Siemens S7-1200 / S7-1500\nAMS Studio — a separate commissioning laptop (Windows or Linux)",
    "uk": "Windows або Linux x86_64 на кожній робочій станції\nДві мережеві карти на станцію для мереж A і B\nКонтролери з Modbus TCP / RTU або Siemens S7-1200 / S7-1500\nAMS Studio — окремий ноутбук налагоджувальника (Windows або Linux)",
}

SEO_TITLE = {
    "": "Marine AMS — судовая SCADA и аварийная сигнализация",
    "en": "Marine AMS — ship SCADA and alarm monitoring system",
    "uk": "Marine AMS — суднова SCADA та аварійна сигналізація",
}
SEO_DESCRIPTION = {
    "": "SCADA и AMS для судов: Modbus, Siemens S7, NMEA 0183, резервированные станции, сети A/B, вахта UMS и AMS Studio. Цена по запросу под проект судна.",
    "en": "SCADA and AMS for ships: Modbus, Siemens S7, NMEA 0183, redundant workstations, A/B networks, UMS watch and AMS Studio. Price on request per ship project.",
    "uk": "SCADA та AMS для суден: Modbus, Siemens S7, NMEA 0183, резервовані станції, мережі A/B, вахта UMS і AMS Studio. Ціна за запитом під проєкт судна.",
}

# Скриншоты галереи: файл → подпись (RU, EN, UK). Первый — обложка.
SCREENSHOTS = [
    ("hmi_overview.png", "Обзор: главный двигатель, электростанция, танки и навигационные данные",
     "Overview: main engine, power plant, tanks and navigation data",
     "Огляд: головний двигун, електростанція, танки та навігаційні дані"),
    ("hmi_alarms.png", "Список аварий", "Alarm list", "Список аварій"),
    ("hmi_me.png", "Главный двигатель", "Main engine", "Головний двигун"),
    ("hmi_msb.png", "Главный распределительный щит", "Main switchboard", "Головний розподільний щит"),
    ("hmi_failover.png", "Узел сервера 1 отключён — станция работает через узел 2",
     "Server node 1 is down — the workstation runs through node 2",
     "Вузол сервера 1 вимкнено — станція працює через вузол 2"),
    ("hmi_sync.png", "Система: ревизия конфигурации, целостность и резервирование узлов",
     "System: configuration revision, integrity and node redundancy",
     "Система: ревізія конфігурації, цілісність і резервування вузлів"),
    ("hmi_tls_security.png", "Связь по TLS (wss://) с закреплённым сертификатом и журнал аудита",
     "TLS (wss://) with a pinned certificate and the audit trail",
     "Зв'язок через TLS (wss://) із закріпленим сертифікатом і журнал аудиту"),
    ("studio_pages.png", "AMS Studio: редактор мнемосхем", "AMS Studio: mimic editor", "AMS Studio: редактор мнемосхем"),
    ("studio_tags.png", "AMS Studio: теги и аварии", "AMS Studio: tags and alarms", "AMS Studio: теги та аварії"),
    ("studio_element_library.png", "AMS Studio: библиотека элементов", "AMS Studio: element library",
     "AMS Studio: бібліотека елементів"),
    ("service_devices.png", "Сервисное меню: устройства и каналы", "Service menu: devices and channels",
     "Сервісне меню: пристрої та канали"),
]
