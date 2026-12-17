#!/bin/sh
# Проверка архива журнала (ADR-029): последняя полная копия + весь журнал после неё
# разворачиваются во временную папку и запускаются отдельно — так видно, что вернуться
# на любой момент действительно можно. Рабочая база не трогается.
. "$(dirname "$0")/common.sh"
BASE="$BACKUP_DIR/base"
tmp=/tmp/pitr-check
sock=/tmp/pitr-sock
latest=$(ls -1d "$BASE"/base-* 2>/dev/null | grep -v '\.part$' | sort -r | head -n1 || true)
if [ -z "$latest" ]; then
    set_status pitr_check "{\"ok\": false, \"at\": \"$(now)\", \"error\": \"полной копии ещё нет\"}"
    exit 1
fi
cleanup() {
    su-exec postgres pg_ctl -D "$tmp" -m immediate stop >/dev/null 2>&1 || true
    rm -rf "$tmp" "$sock"
}
bad() {
    cleanup
    set_status pitr_check "{\"ok\": false, \"at\": \"$(now)\", \"base\": \"$(basename "$latest")\", \"error\": \"$1\"}"
    echo "ОШИБКА проверки журнала: $1" >&2
    exit 1
}
cleanup
mkdir -p "$tmp" "$sock"
tar -xzf "$latest/data/base.tar.gz" -C "$tmp" || bad "полная копия не распаковывается"
[ -f "$latest/data/pg_wal.tar.gz" ] && tar -xzf "$latest/data/pg_wal.tar.gz" -C "$tmp/pg_wal"
touch "$tmp/recovery.signal"
cat >> "$tmp/postgresql.auto.conf" <<CONF
restore_command = 'gunzip -c $BACKUP_DIR/wal/%f.gz > %p'
recovery_target_action = 'promote'
archive_mode = 'off'
CONF
chown -R postgres:postgres "$tmp" "$sock"
chmod 700 "$tmp"
su-exec postgres pg_ctl -D "$tmp" -l "$tmp/check.log" -w -t 900 \
    -o "-c listen_addresses='' -k $sock -p 5499 -c archive_mode=off -c hba_file=$tmp/pg_hba.conf" start \
    >/dev/null || bad "база из копии и журнала не запускается (см. $tmp/check.log)"
q() { su-exec postgres psql -h "$sock" -p 5499 -d "$PGDATABASE" -tAc "$1"; }
i=0
until [ "$(q 'select not pg_is_in_recovery()' 2>/dev/null)" = "t" ]; do
    i=$((i + 1)); [ "$i" -lt 900 ] || bad "журнал не применился за 15 минут"; sleep 1
done
visits=$(q "select count(*) from medical_visit")
last=$(q "select to_char(max(t), 'DD.MM.YYYY HH24:MI') from (select max(updated_at) t from medical_visit union all select max(updated_at) from inventory_stockdocument union all select max(updated_at) from billing_invoice) x")
cleanup
set_status pitr_check "{\"ok\": true, \"at\": \"$(now)\", \"base\": \"$(basename "$latest")\", \"visits\": $visits, \"last_change\": \"$last\"}"
echo "Проверка архива журнала пройдена: $(basename "$latest") + журнал — записей медкарты $visits, последнее изменение $last"
