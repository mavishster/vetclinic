"""Журнал действий сотрудников (GET /api/core/audit/): ?from=&to=&user=&section=&before=."""

from datetime import date
from typing import Any

from django.contrib.auth import get_user_model
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from core import audit


def _day(value: Any, name: str) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValidationError({name: "Дата в виде ГГГГ-ММ-ДД."}) from exc


class AuditLogView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request: Request) -> Response:
        if not request.user.has_perm("core.view_audit_log"):
            raise PermissionDenied("Нет права смотреть журнал действий.")
        p = request.query_params
        data = audit.feed(
            _day(p.get("from"), "from"),
            _day(p.get("to"), "to"),
            user=p.get("user") or "",
            section=p.get("section") or "",
            before=p.get("before") or "",
            people_only=p.get("people") == "1",
        )
        if not p.get("before"):
            users = get_user_model().objects.order_by("last_name", "first_name", "username")
            data["users"] = [
                {"id": str(u.pk), "name": u.get_full_name() or u.username} for u in users
            ]
            data["sections"] = audit.sections()
        return Response(data)
