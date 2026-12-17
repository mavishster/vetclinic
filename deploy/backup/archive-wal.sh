#!/bin/sh
# Архив журнала изменений базы (WAL, ADR-029). Вызывает сам PostgreSQL (archive_command)
# для каждого готового куска журнала — не реже раза в минуту (archive_timeout).
# Код возврата 0 — кусок надёжно в архиве; иначе PostgreSQL придержит его и повторит.
#   $1 — путь к куску (%p), $2 — его имя (%f)
set -eu
src="$1"; name="$2"
dir="${WAL_ARCHIVE_DIR:-/backups/wal}"
[ -d "$dir" ] || exit 1  # папку готовит контейнер backup; пока её нет — повторим позже
dest="$dir/$name.gz"
if [ -f "$dest" ]; then
    # Повтор после сбоя: тот же кусок уже в архиве — подтверждаем, другой — не затираем.
    gunzip -c "$dest" | cmp -s - "$src" && exit 0
    echo "В архиве журнала уже есть другой $name — не перезаписываю" >&2
    exit 1
fi
gzip -c "$src" > "$dest.part"
sync "$dest.part" 2>/dev/null || sync
mv "$dest.part" "$dest"
