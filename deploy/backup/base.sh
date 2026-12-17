#!/bin/sh
# Полная копия базы для архива журнала (ADR-029): раз в неделю. Восстановление на любую
# секунду = последняя полная копия до этой секунды + куски журнала после неё.
# Старые полные копии и журнал, который ни к одной из них уже не нужен, удаляются:
# хранится столько, чтобы вернуться на любой момент последних KEEP_DAYS дней.
. "$(dirname "$0")/common.sh"
BASE="$BACKUP_DIR/base"
WAL="$BACKUP_DIR/wal"
mkdir -p "$BASE"
name="base-$(date +%Y-%m-%d_%H%M)"
fail() {
    rm -rf "$BASE/$name.part"
    set_status base "{\"ok\": false, \"at\": \"$(now)\", \"error\": \"$1 — см. журнал контейнера backup\"}"
    echo "ОШИБКА полной копии: $1" >&2
    exit 1
}
mkdir -p "$BASE/$name.part"
touch "$BASE/$name.part/started"  # момент начала: журнал до него этой копии не нужен
pg_basebackup -D "$BASE/$name.part/data" -Ft -z -X fetch --checkpoint=fast -l "$name" \
    || fail "pg_basebackup не выполнился"
mv "$BASE/$name.part" "$BASE/$name"

# Хранить: все полные копии моложе KEEP_DAYS и ещё одну, более раннюю, — с неё начинается
# окно восстановления. Остальные удалить, а с ними — журнал старше самой ранней копии.
oldest=""
window_start_found=0
for dir in $(ls -1d "$BASE"/base-* 2>/dev/null | grep -v '\.part$' | sort -r); do
    if [ "$window_start_found" -eq 1 ]; then
        rm -rf "$dir"
        continue
    fi
    oldest="$dir"
    [ -n "$(find "$dir/started" -mtime "+$KEEP_DAYS" 2>/dev/null)" ] && window_start_found=1
done
if [ -n "$oldest" ] && [ -d "$WAL" ]; then
    # Файлы истории ветвей (*.history) маленькие и нужны при восстановлении — не трогаем.
    find "$WAL" -maxdepth 1 -type f -name '*.gz' ! -name '*.history.gz' ! -newer "$oldest/started" -delete
fi
kb=$(du -sk "$BASE/$name" | cut -f1)
set_status base "{\"ok\": true, \"at\": \"$(now)\", \"name\": \"$name\", \"kb\": $kb}"
echo "Полная копия базы готова: $name — ${kb} КБ"
