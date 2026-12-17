"""API блокировки правки (ADR-029).

Запись указывается как «модуль.модель» и id: {"model": "medical.visit", "id": "…", "tab": "…"}.
Правило: работать с блокировкой записи может тот, у кого есть право изменять эту запись.
"""

from typing import Any

from django.apps import apps
from django.core.exceptions import ObjectDoesNotExist
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from core import locks
from core.api.mixins import locked_response
from core.services import PinError

# Записи, которые правит один человек за раз (ADR-029). Новые добавляются сюда.
LOCKABLE = {"medical.visit", "inventory.stockdocument"}


class LockSerializer(serializers.Serializer):  # type: ignore[type-arg]
    model = serializers.CharField()
    id = serializers.UUIDField()
    tab = serializers.CharField(max_length=64, required=False, default="")
    action = serializers.ChoiceField(
        choices=["status", "acquire", "heartbeat", "release", "request", "handover", "force"]
    )
    pin = serializers.CharField(required=False, default="")


def _target(request: Request, label: str, pk: Any) -> Any:
    if label not in LOCKABLE:
        raise ValidationError({"model": ["Эту запись не блокируют."]})
    model = apps.get_model(label)
    app, name = label.split(".")
    if not request.user.has_perm(f"{app}.change_{name}"):
        raise PermissionDenied("Нет права изменять эту запись.")
    try:
        return model._base_manager.get(pk=pk)
    except ObjectDoesNotExist as error:
        raise NotFound("Запись не найдена.") from error


class LockView(APIView):
    """POST /api/core/locks/ {model, id, tab, action[, pin]} → состояние блокировки."""

    permission_classes = [IsAuthenticated]

    def post(self, request: Request) -> Response:
        data = LockSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        params = data.validated_data
        obj = _target(request, params["model"], params["id"])
        user, tab, action = request.user, params["tab"], params["action"]
        try:
            if action in ("acquire", "heartbeat"):
                locks.acquire(obj, user, tab)  # type: ignore[arg-type]
            elif action == "release":
                locks.release(obj, user, tab)  # type: ignore[arg-type]
            elif action == "request":
                locks.request_edit(obj, user)  # type: ignore[arg-type]
            elif action == "handover":
                locks.handover(obj, user, tab)  # type: ignore[arg-type]
            elif action == "force":
                locks.force_release(obj, user, params["pin"])  # type: ignore[arg-type]
        except locks.LockError as error:
            return locked_response(error)
        except PermissionError as error:
            raise PermissionDenied(str(error)) from error
        except PinError as error:
            raise ValidationError({"pin": [str(error)]}) from error
        # «Отметка изменений»: по ней страница просмотра понимает, что запись пора перечитать.
        # У записей со строками строки меняются без версии самой записи — модель знает как.
        stamp = (
            obj.change_stamp() if hasattr(obj, "change_stamp") else getattr(obj, "version", None)
        )
        return Response({**locks.info(obj, user, tab), "version": str(stamp)})  # type: ignore[arg-type]
