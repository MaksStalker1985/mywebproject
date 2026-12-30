# Развёртывание TechVault на Ubuntu Server

Схема: **nginx** (HTTPS от Let's Encrypt, статика, обложки и аватары) → **gunicorn** (Django, сервис systemd)
→ **PostgreSQL** (база) + **Redis** (общий кеш). Проверено для Ubuntu 22.04 и 24.04.

```
Интернет ──443──> nginx ──/run/django-site.sock──> gunicorn (Django) ──> PostgreSQL
                    │                                              └──> Redis
                    ├── /static/              → /var/www/django-site/staticfiles
                    ├── /media/covers|avatars → /var/www/django-site/media
                    └── /protected-media/ (internal) ← X-Accel-Redirect после проверки покупки
```

| Что | Где |
|---|---|
| Код (git-репозиторий, manage.py) | `/var/www/django-site` |
| Виртуальное окружение | `/var/www/django-site/venv` |
| Загруженные файлы (обложки, аватары, установщики) | `/var/www/django-site/media` |
| Собранная статика | `/var/www/django-site/staticfiles` |
| Сокет gunicorn | `/run/django-site.sock` (создаёт `django-site.socket`) |
| Конфиг nginx | `/etc/nginx/sites-available/django-site` |
| Настройки и секреты | `/etc/techvault/techvault.env` (640, root:techvault) |
| Сервис | `django-site.service` + `django-site.socket` (пользователь `techvault`) |
| Резервные копии | `/var/backups/techvault` |

## Запуск techvault.tech — коротко

Что уже проверено по DNS (6 ноября 2026): `techvault.tech` и `www.techvault.tech` указывают на
**72.60.17.152** (VPS Hostinger, IPv6 `2a02:4780:c:a2ee::1`), почта домена — **Hostinger Mail**
(`mx1/mx2.hostinger.com`, SPF настроен). На сервере уже отвечает nginx (страница по умолчанию),
а **порт 443 закрыт** — откройте его до установки.

1. **Откройте порты 80 и 443** в hPanel Hostinger: VPS → Безопасность → Файрвол (если он включён).
   Если на сервере включён `ufw`, install.sh сам разрешит «Nginx Full».
2. **Проверьте IPv6**: на сервере выполните `ip -6 addr show scope global`. Если адреса
   `2a02:4780:c:a2ee::1` там нет — удалите AAAA-запись в DNS Hostinger, иначе Let's Encrypt не выдаст
   сертификат (install.sh тоже предупредит).
3. **Код на сервер.** Отправьте ветку в GitHub со своего компьютера:

   ```powershell
   git push -u origin deploy-ubuntu
   ```

4. **Прежний проект.** Если в `/var/www/django-site` уже лежит другой проект (не этот git-репозиторий),
   перенесите его — install.sh не станет ничего затирать и остановится с подсказкой:

   ```bash
   sudo mv /var/www/django-site /var/www/django-site.old
   ```

   Прежние юниты systemd, которые слушают `/run/django-site.sock`, и прежний конфиг nginx для домена
   install.sh отключит сам и сохранит их копии с суффиксом `.bak-<дата>`.

5. **Установка** (на сервере, под пользователем с sudo):

   ```bash
   git clone -b deploy-ubuntu https://github.com/MaksStalker1985/mywebproject.git /tmp/techvault
   sudo DOMAIN=techvault.tech WWW=1 LETSENCRYPT_EMAIL=support@techvault.tech \
        ADMIN_EMAIL=support@techvault.tech SMTP_USER=ваш-ящик@techvault.tech \
        REPO_URL=https://github.com/MaksStalker1985/mywebproject.git BRANCH=deploy-ubuntu \
        bash /tmp/techvault/deploy/install.sh
   ```

   Если репозиторий приватный — на сервере понадобится доступ к нему (deploy key или токен).
   По ходу установки скрипт спросит:
   - **адрес и пароль настоящего почтового ящика** для отправки писем через `smtp.hostinger.com:465`.
     `support@techvault.tech` — алиас: письма уходят от его имени и ответы приходят на него, но войти
     в SMTP через алиас нельзя, поэтому нужен ящик, к которому он привязан (адрес можно сразу передать
     в `SMTP_USER=`);
   - **пароль администратора сайта** (логин `admin`) — придумайте отдельный надёжный пароль,
     не совпадающий с паролем почты.

   Пароли вводятся только в терминале сервера и сохраняются в `/etc/techvault/techvault.env`
   (доступ только у root и сервиса) — в git и в код они не попадают.
6. **Реквизиты продавца.** Войдите `https://techvault.tech/ru/manage/` → **Страницы** и в
   «Условия использования» и «Политика конфиденциальности» замените строку в квадратных скобках на
   ФОП/компанию, страну и адрес. Платёжные системы проверяют эти страницы перед подключением.
7. **Платежи (Paddle).** Сначала всё проверяется в песочнице (sandbox-vendors.paddle.com, тестовые карты),
   затем то же самое повторяется в боевом кабинете (vendors.paddle.com).
   1. **Ключи** — в кабинете Paddle → Developer tools → Authentication создайте API key
      (`pdl_sdbx_apikey_…` / `pdl_live_apikey_…`; права на запись: transactions, adjustments, subscriptions,
      notification settings) и Client-side token (`test_…` / `live_…`). Вставьте их в **Панель → Заказы →
      Способы оплаты → Подключение Paddle** (страница доступна только суперпользователю).
   2. Там же нажмите **«Подключить уведомления»** (сайт сам создаст адрес в Paddle и сохранит секрет) и
      **«Включить»**. В песочнице оплату картой видят только администраторы.
      Ключи лежат в базе зашифрованными ключом из `DJANGO_SECRET_KEY`: если его сменить, ключи Paddle нужно
      ввести заново. При восстановлении копии базы на другом
      сервере перенесите и `/etc/techvault/techvault.env`.

      Вместо Панели ключи можно держать в `/etc/techvault/techvault.env` (`PAYMENTS_PROVIDER=paddle`,
      `PADDLE_SANDBOX`, `PADDLE_API_KEY`, `PADDLE_CLIENT_TOKEN`, `PADDLE_WEBHOOK_SECRET`; секрет печатает
      `sudo techvault-manage paddle setup-webhook https://techvault.tech`). Режим, включённый в Панели, важнее файла.
   3. **В кабинете Paddle:** Checkout → Checkout settings → Default payment link
      `https://techvault.tech/payments/paddle/pay/`; для боевого режима — Checkout → Website approval
      (добавьте techvault.tech и дождитесь одобрения).
   4. **Проверка:** `sudo techvault-manage paddle check` — режим, ключи, доступ к API и подписка на события.
      Купите платную игру тестовой картой `4242 4242 4242 4242` (любая будущая дата, CVC `100`):
      заказ в **Панели управления → Заказы** станет «Оплачен», игра — доступна для скачивания.
   5. **Возврат:** кнопка «Возврат» в **Заказах** отправляет полный возврат в Paddle и закрывает доступ.
      Возвраты и чарджбэки, оформленные в кабинете Paddle или банком покупателя, сайт получает сам.
8. **Каталог.** Добавьте игры и программы через **Панель управления → Игры и ПО**, создайте разделы форума.
9. **Проверка почты.** Выйдите и нажмите «Забыли пароль?» — письмо должно прийти с `support@techvault.tech`.
   Чтобы письма не попадали в спам, в hPanel → Почта → Настройки DNS включите **DKIM** и добавьте **DMARC**
   (SPF уже есть).

## 1. Что нужно заранее

- Сервер с Ubuntu, доступ по SSH с правами sudo. Хватит 1–2 vCPU и 2 ГБ RAM; место на диске — под
  установочные файлы игр.
- Домен, у которого **A-запись** (и AAAA для IPv6) указывает на IP сервера, — без этого Let's Encrypt не
  выдаст сертификат.
- Открытые порты 22, 80, 443. Если включаете файрвол:

  ```bash
  sudo ufw allow OpenSSH && sudo ufw allow "Nginx Full" && sudo ufw enable
  ```

## 2. Перенести код на сервер

**Вариант А — через git (удобнее для обновлений).** Отправьте проект в приватный репозиторий
(GitHub, GitLab), на сервере установщик склонирует его сам. Для приватного репозитория добавьте на сервер
deploy key или используйте HTTPS-токен.

**Вариант Б — копированием** с вашего компьютера (PowerShell, без `.venv`, базы и `media`):

```powershell
git archive --format=tar.gz -o techvault.tar.gz HEAD
scp techvault.tar.gz user@SERVER:/tmp/
```

```bash
sudo mkdir -p /var/www/django-site && sudo tar -xzf /tmp/techvault.tar.gz -C /var/www/django-site
```

`git archive` берёт только закоммиченные файлы — сначала закоммитьте изменения.

## 3. Установка

Вариант А:

```bash
git clone https://github.com/you/techvault.git /tmp/techvault
sudo DOMAIN=example.com LETSENCRYPT_EMAIL=you@example.com \
     REPO_URL=https://github.com/you/techvault.git bash /tmp/techvault/deploy/install.sh
```

Вариант Б:

```bash
sudo DOMAIN=example.com LETSENCRYPT_EMAIL=you@example.com bash /var/www/django-site/deploy/install.sh
```

Добавьте `WWW=1`, если нужен ещё и `www.example.com`. Без `LETSENCRYPT_EMAIL` сайт поднимется по HTTP —
удобно для первой проверки; потом запустите скрипт ещё раз с e-mail.

Скрипт ставит пакеты, создаёт системного пользователя `techvault`, базу PostgreSQL со случайным паролем,
`/etc/techvault/techvault.env` со случайным `DJANGO_SECRET_KEY`, применяет миграции, собирает статику,
запускает сервис, настраивает nginx и получает сертификат. Повторный запуск безопасен: пароли, база,
`.env` и nginx-конфиг с сертификатом не перезаписываются.

## 4. После установки

1. **Администратор** (демо-данные `seed_demo` на сервере не запускайте — у них известные пароли; команда
   и не запустится при `DJANGO_DEBUG=0`):

   ```bash
   sudo techvault-manage createsuperuser
   ```

2. **Почта** — без неё не работают «Забыли пароль?» и уведомления формы связи. Впишите SMTP
   (своего почтового сервиса: Mailgun, SendGrid, Яндекс 360, Google Workspace…):

   ```bash
   sudo nano /etc/techvault/techvault.env     # EMAIL_HOST, EMAIL_HOST_USER, EMAIL_HOST_PASSWORD, DEFAULT_FROM_EMAIL, EMAIL_REPLY_TO
   sudo systemctl restart django-site
   ```

   `EMAIL_HOST_USER` — настоящий ящик (логин SMTP), `DEFAULT_FROM_EMAIL` и `EMAIL_REPLY_TO` — адрес, от
   имени которого уходят письма и на который отвечают (например, алиас `support@`). Проверка:
   `sudo techvault-manage sendtestemail ваш@адрес`.

   Чтобы письма не попадали в спам, настройте у домена SPF, DKIM и DMARC по инструкции почтового сервиса.

3. **Платежи** — в том же файле: `PAYMENTS_PROVIDER` (`paddle` или `stripe`), `PAYMENTS_CURRENCY` (начальная валюта — потом её меняют в Панели → Заказы → 💱 Валюта) и ключи. Счета через Payoneer включаются в Панели → Заказы → 🧾 Счета и Payoneer.
   Адреса для кабинета платёжной системы:
   - Paddle: Default payment link `https://example.com/payments/paddle/pay/`,
     уведомления `https://example.com/payments/webhook/paddle/`;
   - Stripe: webhook `https://example.com/payments/webhook/stripe/`.

4. **Разделы форума и каталог** — заполните через панель управления `https://example.com/ru/manage/`.

5. **HSTS** — когда убедитесь, что HTTPS работает, увеличьте `DJANGO_HSTS_SECONDS=31536000`.
   `DJANGO_HSTS_SUBDOMAINS=1` включайте, только если все поддомены тоже работают по HTTPS.

## 5. Обновление

После изменений в коде:

```bash
sudo bash /var/www/django-site/deploy/update.sh            # git pull + зависимости + миграции + статика + перезапуск
```

Если код копируете архивом: распакуйте его поверх `/var/www/django-site` и запустите
`sudo NO_PULL=1 bash /var/www/django-site/deploy/update.sh`.

## 5а. Лицензии DiskForge (подписанные)

Сайт подписывает лицензии DiskForge (`DFLICENSE1`, код `DF2-…`) закрытым ключом издателя. Ключ лежит
**только** в папке, которую не могут читать обычные пользователи; в репозиторий, static и media он не попадает.

1. Обновите сайт (`deploy/update.sh`) — применятся миграции и установится `cryptography`.
2. Скопируйте `signing-private.pem` на сервер по защищённому каналу во временное место, например
   `scp signing-private.pem user@techvault.tech:/tmp/`, и выполните:

   ```bash
   sudo bash /var/www/django-site/deploy/install_diskforge_key.sh /tmp/signing-private.pem --remove-source
   ```

   Скрипт проверяет, что ключ совпадает с открытым ключом DiskForge (`deploy/diskforge-publisher-public-key.hex`),
   кладёт его в `/etc/techvault/diskforge` (папка 0700, файл 0400, владелец — пользователь сервиса `techvault`;
   группе `www-data`, общей с nginx, доступа нет), прописывает `DISKFORGE_LICENSE_PRIVATE_KEY` в
   `/etc/techvault/techvault.env`, затирает временную копию и перезапускает сайт. Не создавайте новый ключ —
   DiskForge проверяет существующий. Для Windows-машины есть `deploy/install-diskforge-key.ps1` (запуск от
   имени администратора).
4. Издания DiskForge — одной командой (повторный запуск безопасен, цены и тексты из Панели не меняет):
   ```bash
   sudo techvault-manage setup_diskforge_editions
   ```
   Создаются бессрочные Personal (один компьютер, код оборудования), Technician, Company (места Technician,
   цена за место — покупатель указывает количество, каждое место — отдельная подписанная лицензия) и
   Corporate (один ключ на список компьютеров, до 64; цена за компьютер, без цены — «Запросить предложение»).
   Personal, Technician и Corporate на 1 год создаются снятыми с продажи: укажите цену и включите «продаётся».
   Другой срок — отдельный тип подписки с нужным сроком. Corporate и лицензии со сроком работают только в
   DiskForge 2.2.8 и новее — сначала выложите эту версию для скачивания. Затем Панель → Игры и ПО → DiskForge → 💶 Издания и цены:
   укажите цены Personal, Technician и Company (за одно место), при необходимости Lifetime Upgrades и функции.
   Пока цены нет, издание показывается «Цена по запросу».
5. Сотрудникам, которые выдают лицензии, назначьте в Django admin права `view/add/change_licenseorder`,
   `verify_payment`, `issue_license`, `view_issuedlicense` (суперпользователю уже доступно всё).

Как работает: оплаченный заказ (по счёту или картой) создаёт заказ DiskForge «ожидает проверки».
Администратор сверяет оплату и в Django admin → «Заказы DiskForge» выполняет «Подтвердить проверенную оплату и
выдать лицензию». Покупателю уходит письмо с файлом `.license` и кодом активации, они же — в кабинете.
Код оборудования Personal покупатель указывает при покупке, в кабинете или присылает по e-mail — тогда
впишите его в заказ DiskForge до выдачи. Заявку, пришедшую по почте, можно оформить сразу в «Заказы DiskForge»
→ «Добавить». Возврат денег выданную офлайн-лицензию не отзывает.
Для Corporate покупатель указывает в кабинете компанию и коды всех компьютеров. При продлении подписки сайт
создаёт заказ на новый ключ с новым сроком — его тоже нужно подтвердить. Продлить срок или изменить список
компьютеров вручную: в программе администратора — «Перевыпустить с новыми условиями».

## 5б. Лендинг Marine AMS (SCADA для судов)

Тексты (ru/en/uk) и скриншоты — в репозитории (`catalog/content/marine_ams/`), взяты из проекта Marine AMS.
После обновления (`update.sh`):
```bash
sudo techvault-manage import_marine_ams
```
Создаётся черновик «Marine AMS» с ценой по запросу: вместо «Купить» — «Запросить предложение» (форма
корпоративного заказа), онлайн-оплаты нет. Проверьте страницу в Панели и опубликуйте («опубликовано») или
запустите команду с `--publish`. Повторный запуск безопасен: заполняет только пустые поля и не дублирует
скриншоты (`--update-texts` — перезаписать тексты, `--replace-screenshots` — загрузить скриншоты заново).
Рекламные кадры: Панель → Marine AMS → «Рекламные кадры» — рисуются из скриншотов и главных возможностей.

## 5в. Программа администратора (Windows)

Сайт отдаёт API для настольной программы TechVault Admin: `/api/admin/v1/`. Отдельной настройки сервера не нужно —
достаточно обычного обновления (`update.sh`): применятся миграции `adminapi` и `core`, nginx уже передаёт всё нужное.
API работает только по HTTPS.

Вход в программу — логин и пароль от Панели. Подключённые компьютеры и журнал действий: Панель → «Программа
администратора». Там же потерянный компьютер отключается кнопкой «Отключить»; смена пароля отключает все
компьютеры пользователя. Описание API — `docs/admin-api.md`.

Через программу доступны и разделы Панели: главная, тексты и картинки, каталог, новости, форум, оплата, пользователи.
Сначала обновляйте сайт, потом программу: разделы и формы программа получает от сайта.

## 6. Резервные копии

```bash
sudo bash /var/www/django-site/deploy/backup.sh            # база + media + .env в /var/backups/techvault
sudo crontab -e                                          # ежедневно в 03:30:
# 30 3 * * * /bin/bash /var/www/django-site/deploy/backup.sh >/var/log/techvault-backup.log 2>&1
```

Копии старше 14 дней удаляются. Храните копии ещё и вне сервера (rsync, S3, облачный диск) — копия на том
же диске не спасёт при его потере. Команды восстановления — в конце `deploy/backup.sh`.

## 7. Диагностика

| Проблема | Что смотреть |
|---|---|
| 502 Bad Gateway | `sudo systemctl status django-site django-site.socket`, `sudo journalctl -u django-site -n 100` |
| 400 Bad Request | домен не в `DJANGO_ALLOWED_HOSTS` |
| 403 CSRF при отправке форм | адрес сайта не в `DJANGO_CSRF_TRUSTED_ORIGINS` (с `https://`) |
| Нет стилей | `sudo techvault-manage collectstatic --noinput`, права на `/var/www/django-site/staticfiles` |
| Не скачиваются игры | файл есть в `/var/www/django-site/media/downloads`, `DJANGO_DOWNLOADS_ACCEL_PREFIX=/protected-media` |
| Ошибки nginx | `sudo nginx -t`, `sudo tail -f /var/log/nginx/error.log` |
| Не приходят письма | `sudo journalctl -u django-site | grep -i smtp`, настройки SMTP |
| Сертификат | `sudo certbot renew --dry-run` (продление автоматическое, таймер certbot) |

## Безопасность — что уже сделано

- `DJANGO_DEBUG=0`, без `DJANGO_SECRET_KEY` сайт не запускается; `manage.py check --deploy` при установке.
- HTTPS-редирект, cookie только по HTTPS, HSTS, `X-Frame-Options: DENY`, `nosniff`.
- Установочные файлы платных игр недоступны по прямой ссылке: nginx отдаёт их только после проверки покупки
  в Django (`X-Accel-Redirect`). Напрямую открыты лишь обложки и аватары.
- gunicorn работает от отдельного пользователя без shell, с ограничениями systemd (запись только в `media`).
- Секреты — в `/etc/techvault/techvault.env`, не в коде и не в git.
