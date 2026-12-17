#!/bin/sh
# После restore-at.sh: дождаться, пока база дойдёт до нужного момента и откроется,
# и убрать настройки восстановления. Запускается внутри контейнера db.
set -eu
i=0
until [ "$(psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc 'select not pg_is_in_recovery()' 2>/dev/null)" = "t" ]; do
    i=$((i + 1))
    [ "$i" -lt 600 ] || { echo "База не завершила восстановление за 10 минут — см. журнал контейнера db" >&2; exit 1; }
    sleep 1
done
psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -qc "alter system reset restore_command" \
     -c "alter system reset recovery_target_time" -c "alter system reset recovery_target_action" \
     -c "select pg_reload_conf()" >/dev/null
echo "База восстановлена и открыта."
