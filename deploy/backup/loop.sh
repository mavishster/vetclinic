#!/bin/sh
# Расписание: каждый день в BACKUP_TIME (по умолчанию 02:00) — резервная копия;
# по воскресеньям после неё — полная копия для архива журнала (ADR-029) и проверки
# восстановления. Сразу после запуска тоже делается копия, если сегодня её ещё не было
# (сервер могли выключить ночью). Раз в 10 минут — копия архива на второе устройство.
. "$(dirname "$0")/common.sh"
at="${BACKUP_TIME:-02:00}"
mkdir -p "$BACKUP_DIR" "$BACKUP_DIR/wal" "$BACKUP_DIR/base"
# Архив журнала пишет сам PostgreSQL (пользователь postgres, uid 70 в образе alpine).
chown 70:70 "$BACKUP_DIR/wal"
done_file="$BACKUP_DIR/.last-run"
run() {
    sh "$(dirname "$0")/backup.sh" || true
    if [ "$(date +%u)" = "7" ] || [ -z "$(ls -1d "$BACKUP_DIR"/base/base-* 2>/dev/null | grep -v '\.part$')" ]; then
        sh "$(dirname "$0")/base.sh" || true
        sh "$(dirname "$0")/pitr-check.sh" || true
    fi
    if [ "$(date +%u)" = "7" ] || [ ! -f "$BACKUP_DIR/.restore-checked" ]; then
        sh "$(dirname "$0")/check-restore.sh" && touch "$BACKUP_DIR/.restore-checked" || true
    fi
    sh "$(dirname "$0")/sizes.sh" || true
    date +%Y-%m-%d > "$done_file"
}
echo "Резервное копирование: каждый день в $at, хранится $KEEP_DAYS дней, папка $BACKUP_DIR"
until pg_isready -q; do sleep 3; done
[ "$(cat "$done_file" 2>/dev/null)" = "$(date +%Y-%m-%d)" ] || run
# Архив журнала только что включили (первый запуск после обновления): полная копия сразу,
# не дожидаясь ночи, — с неё начинается возможность вернуться на любую секунду.
if [ -z "$(ls -1d "$BACKUP_DIR"/base/base-* 2>/dev/null | grep -v '\.part$')" ]; then
    sh "$(dirname "$0")/base.sh" && sh "$(dirname "$0")/pitr-check.sh" || true
fi
tick=0
while true; do
    if [ "$(date +%H:%M)" = "$at" ] && [ "$(cat "$done_file" 2>/dev/null)" != "$(date +%Y-%m-%d)" ]; then
        run
    fi
    tick=$((tick + 1))
    if [ $((tick % 20)) -eq 0 ]; then  # 20 × 30 с = 10 минут
        sh "$(dirname "$0")/mirror.sh" || true
    fi
    sleep 30
done
