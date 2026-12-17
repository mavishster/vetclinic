#!/bin/sh
# Восстановление базы НА МОМЕНТ ВРЕМЕНИ по архиву журнала (ADR-029).
# Всё, что внесено после этого момента, пропадёт — во всей системе.
# Запускается через `make restore-at TIME="2026-12-15 17:40:00"`: он останавливает систему
# и базу и вызывает этот скрипт в отдельном контейнере с томом базы.
# Текущая база не удаляется: она переносится в $BACKUP_DIR/before-restore-<время>.
set -eu
BACKUP_DIR="${BACKUP_DIR:-/backups}"
DATA="${PGDATA:-/var/lib/postgresql/data}"
target="${1:?Укажите момент: \"2026-12-15 17:40:00\"}"
target_s=$(date -d "$target" +%s 2>/dev/null) || { echo "Не понял время: $target" >&2; exit 1; }
target_pg=$(date -d "$target" +"%Y-%m-%d %H:%M:%S%z")
[ "$target_s" -le "$(date +%s)" ] || { echo "Момент ещё не наступил: $target" >&2; exit 1; }

# Последняя полная копия, начатая до этого момента.
base=""
for dir in $(ls -1d "$BACKUP_DIR"/base/base-* 2>/dev/null | grep -v '\.part$' | sort -r); do
    if [ "$(stat -c %Y "$dir/started")" -le "$target_s" ]; then base="$dir"; break; fi
done
[ -n "$base" ] || { echo "Нет полной копии раньше $target — так далеко вернуться нельзя." >&2; exit 1; }
echo "Полная копия: $(basename "$base"), журнал — до $target_pg"

aside="$BACKUP_DIR/before-restore-$(date +%Y-%m-%d_%H%M%S)"
mkdir -p "$aside"
echo "Текущая база переносится в $aside"
find "$DATA" -mindepth 1 -maxdepth 1 -exec mv {} "$aside/" \;

tar -xzf "$base/data/base.tar.gz" -C "$DATA"
if [ -f "$base/data/pg_wal.tar.gz" ]; then
    tar -xzf "$base/data/pg_wal.tar.gz" -C "$DATA/pg_wal"
fi
touch "$DATA/recovery.signal"
cat >> "$DATA/postgresql.auto.conf" <<CONF
# Восстановление на момент (restore-at.sh) — снимается после восстановления.
restore_command = 'gunzip -c /backups/wal/%f.gz > %p'
recovery_target_time = '$target_pg'
recovery_target_action = 'promote'
CONF
chown -R postgres:postgres "$DATA"
chmod 700 "$DATA"
echo "Готово к запуску: база восстановится до $target_pg при старте."
