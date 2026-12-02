#!/usr/bin/env bash
# Обновление TechVault на сервере: sudo bash /var/www/django-site/deploy/update.sh
# Если код копируется не через git, сначала скопируйте его в каталог проекта и запустите с NO_PULL=1.
set -euo pipefail

APP_DIR=${APP_DIR:-/var/www/django-site}
VENV=$APP_DIR/venv
SITE=django-site

[[ $EUID -eq 0 ]] || { echo "Запустите через sudo" >&2; exit 1; }

chown -R techvault:www-data "$APP_DIR"
if [[ "${NO_PULL:-0}" != "1" && -d $APP_DIR/.git ]]; then
    echo "==> git pull"
    # Готовые .mo лежат в репозитории; старые версии скрипта пересобирали их на сервере,
    # из-за чего git pull отказывался обновлять. Возвращаем их к версии из git.
    sudo -u techvault git -C "$APP_DIR" checkout -- locale
    sudo -u techvault git -C "$APP_DIR" pull --ff-only
fi
chmod -R g+rX,o-rwx "$APP_DIR"

echo "==> Зависимости"
sudo -u techvault "$VENV/bin/pip" install -q -r "$APP_DIR/requirements-prod.txt"

echo "==> Миграции и статика"
techvault-manage migrate --noinput
techvault-manage collectstatic --noinput -v 0
techvault-manage check --deploy --fail-level ERROR

echo "==> nginx: отдача больших файлов"
install -m 644 "$APP_DIR/deploy/nginx-techvault-files.conf" /etc/nginx/conf.d/techvault-files.conf
if nginx -t 2>/dev/null; then
    systemctl reload nginx
else
    echo "nginx -t не прошёл с techvault-files.conf — файл убран, конфигурация не изменена" >&2
    rm -f /etc/nginx/conf.d/techvault-files.conf
fi

# Старые конфигурации открывали всю папку media и не знали /protected-media/ — исправляем автоматически
echo "==> nginx: закрытая папка media и скачивание через X-Accel"
mapfile -t NGX_FILES < <(grep -lE "location[[:space:]]+/media/[[:space:]]*\{" /etc/nginx/sites-enabled/* 2>/dev/null || true)
if (( ${#NGX_FILES[@]} )); then
    if python3 "$APP_DIR/deploy/fix_nginx_media.py" "${NGX_FILES[@]}"; then
        systemctl reload nginx
    fi
fi

# Проверка конфигурации nginx: скачивание через X-Accel и закрытая папка media
NGX=$(nginx -T 2>/dev/null || true)
if ! grep -q "location /protected-media/" <<<"$NGX"; then
    echo "ВНИМАНИЕ: в nginx нет location /protected-media/ — скачивание файлов не работает." >&2
    echo "          Добавьте блоки из $APP_DIR/deploy/nginx-django-site.conf (см. DEPLOY.md)." >&2
fi
if grep -A3 "location /media/ {" <<<"$NGX" | grep -q "alias"; then
    echo "ВНИМАНИЕ: location /media/ в nginx открывает всю папку media — установочные файлы" >&2
    echo "          платных игр доступны без оплаты. Замените его блоками из deploy/nginx-django-site.conf." >&2
fi

echo "==> Перезапуск"
sed -e "s|/var/www/django-site|$APP_DIR|g" "$APP_DIR/deploy/django-site.service" > /etc/systemd/system/$SITE.service
install -m 644 "$APP_DIR/deploy/django-site.socket" /etc/systemd/system/$SITE.socket
systemctl daemon-reload
systemctl restart $SITE.service
systemctl --no-pager --lines=5 status $SITE.service
