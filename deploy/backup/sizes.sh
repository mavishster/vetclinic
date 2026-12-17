#!/bin/sh
# Сколько места занимает архив (ADR-029): база, журнал, полные копии, файлы, всего.
# Пишется после каждой ночной копии в sizes.json — видно, как архив растёт.
. "$(dirname "$0")/common.sh"
kb() { [ -e "$1" ] && du -sk "$1" | cut -f1 || echo 0; }
db_kb=$(psql -tAc "select pg_database_size(current_database()) / 1024")
dumps_kb=$(du -ck "$BACKUP_DIR"/vetclinic-*.dump 2>/dev/null | tail -n1 | cut -f1)
wal_kb=$(kb "$BACKUP_DIR/wal")
week_wal_kb=$(find "$BACKUP_DIR/wal" -type f -mtime -7 -print0 2>/dev/null | xargs -0 -r du -ck | tail -n1 | cut -f1)
base_kb=$(kb "$BACKUP_DIR/base")
files_kb=$(kb "$BACKUP_DIR/files")
total_kb=$(kb "$BACKUP_DIR")
set_status sizes "{\"at\": \"$(now)\", \"db_kb\": ${db_kb:-0}, \"dumps_kb\": ${dumps_kb:-0}, \"wal_kb\": $wal_kb, \"wal_week_kb\": ${week_wal_kb:-0}, \"base_kb\": $base_kb, \"files_kb\": $files_kb, \"total_kb\": $total_kb}"
echo "Архив: база $((${db_kb:-0} / 1024)) МБ; ночные копии $((${dumps_kb:-0} / 1024)) МБ; журнал $((wal_kb / 1024)) МБ (за неделю $((${week_wal_kb:-0} / 1024)) МБ); полные копии $((base_kb / 1024)) МБ; файлы $((files_kb / 1024)) МБ; всего $((total_kb / 1024)) МБ"
