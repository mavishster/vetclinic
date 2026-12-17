"""Сохранение с проверкой версии для API записей (ADR-029).

Подключается к ModelViewSet записи:

    class VisitViewSet(VersionedUpdateMixin, viewsets.ModelViewSet): ...

PATCH в новом виде:

    {"base_version": 7, "changes": {...}, "original": {...}, "line_ops": [...], "tab": "…"}

- changes — только изменённые поля, original — их значения при загрузке;
- line_ops — операции со строками (core.lines), если у записи есть строки;
- tab — вкладка (для блокировки правки, core.locks).

Запись блокируется в базе на время сохранения; если её с тех пор меняли, правки
объединяются по полям (core.versioning). Конфликт полей или строк — ответ 409:
ничего не сохраняется, страница показывает «ваше / коллеги».
Старый вид PATCH (просто поля) работает как раньше — для экранов, ещё не переведённых.
"""

from typing import Any

from django.db import transaction
from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.request import Request
from rest_framework.response import Response

from core import versioning
from core.locks import LockError


class Locked(APIException):
    """Запись сейчас правит другой (блокировка правки) — для сервисов из сериализатора."""

    status_code = 423
    default_code = "locked"


def locked_response(error: LockError) -> Response:
    lock = error.lock
    return Response(
        {
            "detail": str(error),
            "lock": {
                "user": str(lock.user),
                "user_id": str(lock.user_id),
                "since": lock.acquired_at,
            },
        },
        status=423,
    )


def conflict_response(
    instance: Any, fields: dict[str, Any], lines: list[Any], current: dict[str, Any]
) -> Response:
    by = str(instance.updated_by) if getattr(instance, "updated_by", None) else ""
    return Response(
        {
            "detail": f"Запись изменил{' ' + by if by else 'и другие'} — проверьте, что оставить.",
            "conflicts": fields,
            "line_conflicts": lines,
            "updated_by": by,
            "updated_at": getattr(instance, "updated_at", None),
            "current": current,
        },
        status=status.HTTP_409_CONFLICT,
    )


class VersionedUpdateMixin:
    """PATCH с версией: объединение правок, строки по операциям, конфликт — 409."""

    def apply_line_ops(self, instance: Any, ops: list[dict[str, Any]], tab: str) -> list[Any]:
        """Записать операции со строками; вернуть конфликты строк. Переопределяет модуль."""
        if ops:
            raise ValidationError({"line_ops": ["У этой записи нет строк."]})
        return []

    def check_lock(self, instance: Any, tab: str) -> None:
        """Проверка блокировки правки (запись правит один). По умолчанию — нет."""

    def update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        body = request.data
        if not isinstance(body, dict) or "changes" not in body:
            return super().update(request, *args, **kwargs)  # type: ignore[misc]
        changes = dict(body.get("changes") or {})
        original = dict(body.get("original") or {})
        ops = list(body.get("line_ops") or [])
        tab = str(body.get("tab") or "")
        base_version = body.get("base_version")
        instance = self.get_object()  # type: ignore[attr-defined]
        try:
            with transaction.atomic():
                versioning.lock_row(type(instance), instance.pk)
                instance = self.get_object()  # type: ignore[attr-defined]
                self.check_lock(instance, tab)
                current = self.get_serializer(instance).data  # type: ignore[attr-defined]
                fields = (
                    {}
                    if base_version is not None and int(base_version) == instance.version
                    else versioning.find_conflicts(current, original, changes)
                )
                if fields:
                    return conflict_response(instance, fields, [], current)
                if changes:
                    serializer = self.get_serializer(  # type: ignore[attr-defined]
                        instance, data=changes, partial=True
                    )
                    serializer.is_valid(raise_exception=True)
                    self.perform_update(serializer)  # type: ignore[attr-defined]
                    instance = serializer.instance
                lines = self.apply_line_ops(instance, ops, tab)
                if lines:
                    transaction.set_rollback(True)
                    fresh = self.get_serializer(self.get_object()).data  # type: ignore[attr-defined]
                    return conflict_response(instance, {}, lines, fresh)
        except LockError as error:
            return locked_response(error)
        except versioning.ConflictError as error:
            return conflict_response(instance, error.conflicts, [], {})
        instance = self.get_object()  # type: ignore[attr-defined]
        return Response(self.get_serializer(instance).data)  # type: ignore[attr-defined]
