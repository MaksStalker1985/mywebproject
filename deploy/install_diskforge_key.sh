#!/usr/bin/env bash
# Установка закрытого ключа издателя DiskForge на сервер — в папку, которую не читают обычные пользователи.
#
#   sudo bash /var/www/django-site/deploy/install_diskforge_key.sh /tmp/signing-private.pem [--remove-source]
#
# Ключ сначала скопируйте на сервер по защищённому каналу (scp/SFTP) во временное место. Скрипт:
#   1) проверяет, что это Ed25519-ключ и он совпадает с открытым ключом DiskForge из репозитория;
#   2) кладёт его в /etc/techvault/diskforge: папка 0700, файл 0400, владелец — пользователь сервиса
#      (группа сервиса www-data общая с nginx, поэтому доступа группе нет); root читает и так;
#   3) прописывает путь в /etc/techvault/techvault.env и перезапускает сайт;
#   4) с --remove-source затирает временную копию (shred).
# Ключ не выводится на экран и не попадает в каталог сайта, static или media.
set -euo pipefail

SRC=${1:-}
APP_DIR=${APP_DIR:-/var/www/django-site}
VENV=$APP_DIR/venv
SERVICE_USER=${SERVICE_USER:-techvault}
SITE=${SITE:-django-site}
KEY_DIR=${KEY_DIR:-/etc/techvault/diskforge}
KEY_FILE=$KEY_DIR/signing-private.pem
ENV_FILE=${ENV_FILE:-/etc/techvault/techvault.env}
PUBLIC_HEX_FILE=$APP_DIR/deploy/diskforge-publisher-public-key.hex

[[ $EUID -eq 0 ]] || { echo "Запустите через sudo" >&2; exit 1; }
[[ -n $SRC && -f $SRC ]] || { echo "Укажите путь к signing-private.pem: sudo bash $0 /путь/к/signing-private.pem" >&2; exit 1; }
[[ -f $PUBLIC_HEX_FILE ]] || { echo "Нет $PUBLIC_HEX_FILE — обновите сайт (deploy/update.sh)" >&2; exit 1; }
id "$SERVICE_USER" >/dev/null 2>&1 || { echo "Нет пользователя сервиса $SERVICE_USER" >&2; exit 1; }
case "$(readlink -f "$KEY_DIR")/" in "$(readlink -f "$APP_DIR")"/*)
    echo "Папка ключа не должна быть внутри каталога сайта" >&2; exit 1;; esac

echo "==> Проверка ключа"
"$VENV/bin/python" -I - "$SRC" "$PUBLIC_HEX_FILE" <<'PY'
import hmac, sys
from pathlib import Path
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
key = serialization.load_pem_private_key(Path(sys.argv[1]).read_bytes(), password=None)
if not isinstance(key, Ed25519PrivateKey):
    sys.exit("Это не Ed25519-ключ издателя DiskForge")
actual = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
if not hmac.compare_digest(actual, Path(sys.argv[2]).read_text().strip()):
    sys.exit("Ключ не совпадает с открытым ключом DiskForge — выдача лицензий с ним не заработает")
print("    Ed25519, совпадает с открытым ключом DiskForge")
PY

echo "==> Установка в $KEY_DIR"
install -d -m 0755 -o root -g root "$(dirname "$KEY_DIR")"
install -d -m 0700 -o "$SERVICE_USER" -g root "$KEY_DIR"
install -m 0400 -o "$SERVICE_USER" -g root "$SRC" "$KEY_FILE"
ls -ld "$KEY_DIR" "$KEY_FILE"

echo "==> Путь в $ENV_FILE"
touch "$ENV_FILE"
if grep -q '^DISKFORGE_LICENSE_PRIVATE_KEY=' "$ENV_FILE"; then
    sed -i "s#^DISKFORGE_LICENSE_PRIVATE_KEY=.*#DISKFORGE_LICENSE_PRIVATE_KEY=$KEY_FILE#" "$ENV_FILE"
else
    printf '\n# Закрытый ключ издателя DiskForge (deploy/install_diskforge_key.sh)\nDISKFORGE_LICENSE_PRIVATE_KEY=%s\n' "$KEY_FILE" >> "$ENV_FILE"
fi

echo "==> Проверка доступа"
sudo -u "$SERVICE_USER" test -r "$KEY_FILE" || { echo "Пользователь сервиса не может прочитать ключ" >&2; exit 1; }
if sudo -u nobody test -r "$KEY_FILE" 2>/dev/null; then echo "Ключ доступен посторонним!" >&2; exit 1; fi
echo "    читает только $SERVICE_USER (и root)"

if [[ "${2:-}" == "--remove-source" ]]; then
    shred -u "$SRC" && echo "==> Временная копия $SRC затёрта"
else
    echo "    Временную копию удалите сами: shred -u $SRC"
fi

systemctl restart "$SITE" && echo "==> Сайт перезапущен. Лицензии DiskForge можно выдавать."
