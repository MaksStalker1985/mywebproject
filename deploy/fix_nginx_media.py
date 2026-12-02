#!/usr/bin/env python3
"""Исправляет location /media/ в конфигурации nginx сайта TechVault.

Старые конфигурации отдавали всю папку media (`location /media/ { alias …/media/; }`), из-за чего
установочные файлы платных игр скачивались без оплаты, а скачивание через X-Accel-Redirect не работало
(нет `location /protected-media/`). Скрипт в каждом server-блоке, где есть такой location:
- открывает только обложки и аватары (/media/covers/, /media/avatars/);
- закрывает остальное (`return 404`);
- добавляет внутренний `location /protected-media/`, куда Django отправляет оплаченные скачивания.

Запуск (update.sh делает это сам): python3 fix_nginx_media.py /etc/nginx/sites-enabled/techvault.tech
Перед изменением копия сохраняется в /var/backups/nginx-techvault/ (не в sites-enabled — оттуда nginx
читает все файлы); если `nginx -t` не проходит, файл восстанавливается.
"""
import os
import re
import shutil
import subprocess
import sys
import time

BACKUP_DIR = "/var/backups/nginx-techvault"
MEDIA_RE = re.compile(r"location\s+/media/\s*\{")
ALIAS_RE = re.compile(r"alias\s+([^;\s]+)\s*;")


def _block_end(text, open_brace):
    """Индекс символа после закрывающей скобки блока, начинающегося с '{' в позиции open_brace."""
    depth = 0
    for i in range(open_brace, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return i + 1
    raise ValueError("незакрытый блок location /media/")


def _replacement(media_root, indent):
    media_root = media_root.rstrip("/") + "/"
    pad = indent
    return (
        f"# TechVault: публичны только обложки и аватары\n"
        f"{pad}location /media/covers/ {{\n"
        f"{pad}    alias {media_root}covers/;\n"
        f"{pad}    expires 7d;\n"
        f"{pad}    add_header X-Content-Type-Options nosniff;\n"
        f"{pad}}}\n"
        f"{pad}location /media/avatars/ {{\n"
        f"{pad}    alias {media_root}avatars/;\n"
        f"{pad}    expires 7d;\n"
        f"{pad}    add_header X-Content-Type-Options nosniff;\n"
        f"{pad}}}\n"
        f"{pad}# Остальное (в т.ч. установочные файлы) — только через Django после проверки покупки\n"
        f"{pad}location /media/ {{\n"
        f"{pad}    return 404;\n"
        f"{pad}}}\n"
        f"{pad}location /protected-media/ {{\n"
        f"{pad}    internal;\n"
        f"{pad}    alias {media_root};\n"
        f"{pad}    add_header X-Content-Type-Options nosniff;\n"
        f'{pad}    add_header Cache-Control "private, no-transform";\n'
        f"{pad}    gzip off;\n"
        f"{pad}    send_timeout 600s;\n"
        f"{pad}}}"
    )


def fix(text):
    """Возвращает (новый текст, число исправленных блоков)."""
    out, pos, fixed = [], 0, 0
    for m in MEDIA_RE.finditer(text):
        if m.start() < pos:
            continue
        end = _block_end(text, m.end() - 1)
        body = text[m.end():end - 1]
        alias = ALIAS_RE.search(body)
        if not alias:  # уже закрыт (return 404) — не трогаем
            continue
        line_start = text.rfind("\n", 0, m.start()) + 1
        indent = re.match(r"[ \t]*", text[line_start:m.start()]).group(0)
        out.append(text[pos:m.start()])
        out.append(_replacement(alias.group(1), indent))
        pos = end
        fixed += 1
    out.append(text[pos:])
    return "".join(out), fixed


def main(paths):
    changed = 0
    for path in paths:
        path = os.path.realpath(path)  # sites-enabled обычно содержит ссылки на sites-available
        with open(path, encoding="utf-8") as f:
            original = f.read()
        if "location /protected-media/" in original:
            continue
        new, fixed = fix(original)
        if not fixed:
            continue
        os.makedirs(BACKUP_DIR, exist_ok=True)
        backup = os.path.join(BACKUP_DIR, f"{os.path.basename(path)}.{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(path, backup)
        with open(path, "w", encoding="utf-8") as f:
            f.write(new)
        if subprocess.run(["nginx", "-t"], capture_output=True).returncode != 0:
            shutil.copy2(backup, path)
            print(f"nginx -t не прошёл после правки {path} — файл восстановлен из {backup}", file=sys.stderr)
            return 1
        print(f"{path}: исправлено блоков location /media/: {fixed} (копия: {backup})")
        changed += 1
    return 0 if changed else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
