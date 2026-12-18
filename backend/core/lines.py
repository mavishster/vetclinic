"""Строки документов: сохранение по изменениям (ADR-029).

Вместо «удалить все строки и записать заново» страница присылает операции:

    {"op": "add", "key": "tmp-1", ...поля}                  — новая строка
    {"op": "update", "id": 12, "version": 3, ...изменённые}  — изменить строку
    {"op": "delete", "id": 13, "version": 1}                 — удалить строку
    {"op": "update", "id": 12, "version": 3, "top": true}    — поднять строку наверх

Новая строка и «top» получают следующий номер порядка (position) в порядке операций:
у документов, где строки показываются «больше — выше» (склад), это верх списка.

Меняются только эти строки. Строку, которую с тех пор изменил или удалил другой,
функция не трогает и возвращает как конфликт; остальные операции применяются, а
откатить ли их — решает вызывающий (API откатывает всё: ADR-029, «ничего не сохраняется»).
Каждое изменение и удаление попадает в журнал строки (LineModel.history).

Правила самой строки (что можно продавать, сколько и т. п.) знает модуль:
он передаёт build(data, line) — собрать несохранённую строку из полей или
бросить свою ошибку с текстом для пользователя.
"""

from collections.abc import Callable, Iterable, Sequence
from typing import Any, TypedDict

from django.db import models
from simple_history.utils import bulk_create_with_history

Build = Callable[[dict[str, Any], Any], models.Model]


class LineConflict(TypedDict):
    id: Any
    op: str
    reason: str  # «changed» — строку изменил другой, «deleted» — строку удалили


class LinesResult(TypedDict):
    keys: dict[str, Any]  # временный ключ новой строки → её id
    conflicts: list[LineConflict]
    changed: int


def line_data(line: models.Model, fields: Iterable[str]) -> dict[str, Any]:
    """Поля строки как данные для build(): FK — id, остальное — значения."""
    data: dict[str, Any] = {}
    for name in fields:
        data[name] = getattr(line, _attname(line, name))
    return data


def _attname(line: models.Model, name: str) -> str:
    """Имя столбца поля: для FK — «item_unit_id», для остальных — само имя."""
    field = line._meta.get_field(name)
    return str(getattr(field, "attname", name))


def sync_lines(
    parent: models.Model,
    related_name: str,
    ops: list[dict[str, Any]],
    build: Build,
    fields: Iterable[str],
) -> LinesResult:
    """Применить операции со строками документа parent (вызывать внутри транзакции).

    related_name — имя связи строк у документа («lines»), fields — поля строки, которые
    правит страница (из них собираются данные для build при изменении строки).
    """
    manager = getattr(parent, related_name)
    model = manager.model
    fk_name = manager.field.name
    fields = list(fields)
    ids = [op["id"] for op in ops if op.get("op") in ("update", "delete")]
    stored = {
        str(line.pk): line
        for line in model._base_manager.select_for_update().filter(pk__in=ids, **{fk_name: parent})
    }
    result: LinesResult = {"keys": {}, "conflicts": [], "changed": 0}
    new_lines: list[tuple[str, models.Model]] = []
    position = _next_position(manager, model)

    for op in ops:
        kind = op.get("op")
        data = {k: v for k, v in op.items() if k not in ("op", "id", "version", "key", "top")}
        if kind == "add":
            line = build(data, None)
            setattr(line, fk_name, parent)
            if hasattr(line, "position") and "position" not in data:
                line.position = position
                position += 1
            new_lines.append((str(op.get("key") or ""), line))
            continue
        current = stored.get(str(op.get("id")))
        if current is None:
            result["conflicts"].append({"id": op.get("id"), "op": str(kind), "reason": "deleted"})
            continue
        if int(op.get("version") or 0) != current.version:
            result["conflicts"].append({"id": current.pk, "op": str(kind), "reason": "changed"})
            continue
        if kind == "delete":
            current.delete()
        elif kind == "update":
            merged = {**line_data(current, fields), **data}
            line = build(merged, current)
            line.pk = current.pk
            setattr(line, fk_name, parent)
            line.version = current.version + 1  # type: ignore[attr-defined]
            if hasattr(line, "position") and op.get("top"):
                line.position = position
                position += 1
            elif hasattr(line, "position") and "position" not in data:
                line.position = current.position
            line.save()
        else:
            raise ValueError(f"Неизвестная операция со строкой: {kind}")
        result["changed"] += 1

    if new_lines:
        created = bulk_create_with_history([line for _, line in new_lines], model)
        for (key, _), line in zip(new_lines, created, strict=True):
            if key:
                result["keys"][key] = line.pk
        result["changed"] += len(created)
    return result


def _next_position(manager: Any, model: type[models.Model]) -> int:
    if not any(f.name == "position" for f in model._meta.get_fields()):
        return 0
    last = manager.order_by("-position").values_list("position", flat=True).first()
    return last + 1 if last is not None else 0


def reconcile(
    parent: models.Model, related_name: str, desired: Sequence[models.Model], fields: Iterable[str]
) -> int:
    """Привести строки документа к списку desired, трогая только то, что изменилось.

    Для записей, которые правит один человек за раз (под блокировкой правки, core.locks):
    страница присылает список целиком, а в базе и в журнале меняются только реальные
    изменения. Строка совпадает, если совпадают поля fields; у совпавшей обновляется
    лишь порядок (position). Изменённая строка в журнале — «удалена старая, добавлена
    новая»: видно, что было и что стало. Возвращает число изменённых строк.
    """
    manager = getattr(parent, related_name)
    model = manager.model
    fk_name = manager.field.name
    fields = list(fields)
    has_position = any(f.name == "position" for f in model._meta.get_fields())

    def key(line: models.Model) -> tuple[Any, ...]:
        return tuple(getattr(line, _attname(line, f)) for f in fields)

    stored: dict[tuple[Any, ...], list[models.Model]] = {}
    for line in manager.all():
        stored.setdefault(key(line), []).append(line)
    changed = 0
    new: list[models.Model] = []
    for position, line in enumerate(desired):
        matches = stored.get(key(line))
        if matches:
            kept = matches.pop(0)
            if has_position and kept.position != position:  # type: ignore[attr-defined]
                kept.position = position  # type: ignore[attr-defined]
                kept.version += 1  # type: ignore[attr-defined]
                kept.save()
                changed += 1
            continue
        setattr(line, fk_name, parent)
        if has_position:
            line.position = position  # type: ignore[attr-defined]
        new.append(line)
    for leftovers in stored.values():
        for line in leftovers:
            line.delete()
            changed += 1
    if new:
        bulk_create_with_history(new, model)
        changed += len(new)
    return changed
