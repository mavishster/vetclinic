#!/bin/sh
# Вторая копия всего архива на другом устройстве (ADR-029): внешний диск, NAS, другой
# компьютер. Включается, когда в .env задан BACKUP_MIRROR_HOST_DIR (в контейнере — /mirror).
# Копируются новые и изменённые файлы; удалённые из архива удаляются и из зеркала,
# чтобы зеркало не росло бесконечно. Пока второго устройства нет — ничего не делает.
. "$(dirname "$0")/common.sh"
MIRROR="${BACKUP_MIRROR_DIR:-/mirror}"
[ -f "$MIRROR/.vetclinic-mirror" ] || exit 0  # метка: зеркало подключено и разрешено
changed=0
(cd "$BACKUP_DIR" && find . -type f ! -name '*.part' ! -name '.*' | sed 's|^\./||') > /tmp/mirror.list
while IFS= read -r f; do
    src="$BACKUP_DIR/$f"; dst="$MIRROR/$f"
    if [ ! -f "$dst" ] || [ "$(stat -c %s "$src")" != "$(stat -c %s "$dst")" ] || [ "$src" -nt "$dst" ]; then
        mkdir -p "$(dirname "$dst")"
        cp -p "$src" "$dst.part" && mv "$dst.part" "$dst" || { echo "Зеркало: не скопирован $f" >&2; exit 1; }
        changed=$((changed + 1))
    fi
done < /tmp/mirror.list
removed=0
(cd "$MIRROR" && find . -type f ! -name '.vetclinic-mirror' | sed 's|^\./||') | grep -Fxv -f /tmp/mirror.list \
    > /tmp/mirror.drop || true
while IFS= read -r f; do rm -f "$MIRROR/$f" && removed=$((removed + 1)); done < /tmp/mirror.drop
find "$MIRROR" -mindepth 1 -type d -empty -delete 2>/dev/null || true
rm -f /tmp/mirror.list /tmp/mirror.drop
[ "$changed" -eq 0 ] && [ "$removed" -eq 0 ] || echo "Зеркало: скопировано $changed, удалено $removed"
set_status mirror "{\"ok\": true, \"at\": \"$(now)\", \"copied\": $changed, \"removed\": $removed}"
