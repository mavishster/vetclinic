"""Проверка версии при сохранении (ADR-029).

Страница присылает только изменённые поля, их значения на момент загрузки
(«было») и версию, которую видела:

    {"base_version": 7, "changes": {"phone": "…"}, "original": {"phone": "…"}}

Если с тех пор запись меняли, правки объединяются по полям: поле, которое другой
не трогал (или изменил так же), применяется; поле, которое другой изменил иначе, —
конфликт. Тогда не сохраняется ничего, и пользователь выбирает, что оставить.
"""

from typing import Any

from django.db import models


class ConflictError(Exception):
    """Запись изменил другой, и те же поля — по-другому. Текст — для пользователя."""

    def __init__(self, conflicts: dict[str, dict[str, Any]], by: str = "", at: Any = None):
        self.conflicts = conflicts
        self.by = by
        self.at = at
        who = f" ({by})" if by else ""
        super().__init__(f"Запись изменили другие{who}: проверьте поля {', '.join(conflicts)}.")


def lock_row(model: type[models.Model], pk: Any) -> None:
    """Заблокировать строку записи до конца транзакции: два сохранения идут по очереди.

    Отдельным запросом без связанных таблиц: FOR UPDATE не ставится на внешние соединения.
    """
    list(model._base_manager.select_for_update().filter(pk=pk).values_list("pk", flat=True))


def find_conflicts(
    current: dict[str, Any], original: dict[str, Any], changes: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    """Поля, которые другой изменил иначе, чем этот пользователь.

    current — запись сейчас, original — «было» у пользователя, changes — «стало».
    Значения сравниваются в том виде, в каком их отдаёт API (строки, числа, списки).
    Поле без «было» считается конфликтным, только если сейчас оно отличается от «стало»
    и от того, что пользователь видел, — то есть «было» обязательно для старых записей.
    """
    conflicts: dict[str, dict[str, Any]] = {}
    for field, mine in changes.items():
        if field not in current:
            continue  # поле только для записи (например, строки) — их проверяет sync_lines
        theirs = current[field]
        if _same(theirs, mine):
            continue  # другой сделал то же самое
        if field in original and _same(theirs, original[field]):
            continue  # другой это поле не трогал
        conflicts[field] = {"mine": mine, "theirs": theirs, "was": original.get(field)}
    return conflicts


def _same(a: Any, b: Any) -> bool:
    """Равенство значений API: «5.000» и «5», «» и None для пустых полей."""
    if a in ("", None) and b in ("", None):
        return True
    if isinstance(a, (int, float, str)) and isinstance(b, (int, float, str)):
        try:
            from decimal import Decimal, InvalidOperation

            return Decimal(str(a)) == Decimal(str(b))
        except (InvalidOperation, ValueError):
            return str(a) == str(b)
    return bool(a == b)
