"""История изменений записи (ADR-029): кто, когда, какие поля, что было и что стало.

GET /api/core/history/?model=medical.visit&id=… → [{at, user, type, changes: [{field, label,
old, new}]}], новые сверху. Вернуть прежнее значение — обычным сохранением со страницы.
Смотреть историю может тот, кто может смотреть саму запись.
"""

from typing import Any

from django.apps import apps
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

# Записи с кнопкой «История изменений». Новые добавляются сюда.
WITH_HISTORY = {"medical.visit", "inventory.stockdocument"}
HIDDEN = {"version", "updated_at", "updated_by", "created_at", "created_by", "node_id"}
LIMIT = 200


def _value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


class HistoryView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request: Request) -> Response:
        label = request.query_params.get("model", "")
        if label not in WITH_HISTORY:
            raise ValidationError({"model": ["У этой записи нет истории изменений."]})
        app, name = label.split(".")
        if not request.user.has_perm(f"{app}.view_{name}"):
            raise PermissionDenied("Нет права смотреть эту запись.")
        model = apps.get_model(label)
        records = list(
            model.history.filter(id=request.query_params.get("id"))  # type: ignore[attr-defined]
            .select_related("history_user")
            .order_by("-history_date")[: LIMIT + 1]
        )
        if not records:
            raise NotFound("Нет истории для этой записи.")
        result = []
        for record, previous in zip(records, [*records[1:], None], strict=True):
            changes = []
            if previous is not None:
                delta = record.diff_against(previous)
                for change in delta.changes:
                    if change.field in HIDDEN:
                        continue
                    field = model._meta.get_field(change.field)
                    changes.append(
                        {
                            "field": change.field,
                            "label": str(getattr(field, "verbose_name", change.field)),
                            "old": _value(change.old),
                            "new": _value(change.new),
                        }
                    )
            if previous is not None and not changes:
                continue  # служебное сохранение без видимых изменений
            result.append(
                {
                    "at": record.history_date,
                    "user": str(record.history_user) if record.history_user else "система",
                    "type": record.history_type,
                    "version": getattr(record, "version", None),
                    "changes": changes,
                }
            )
        return Response(result[:LIMIT])
