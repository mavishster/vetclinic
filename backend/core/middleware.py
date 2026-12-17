"""Журнал отклонённых сохранений (ADR-029).

Любое изменение через API, которое сервер не принял (ответ 400 и выше), записывается
вместе с присланными данными: если страница не сохранила введённое, его можно достать
отсюда. Не пишутся вход в систему (пароль), 401 и 423 (запись правит другой — это
не потеря: введённое остаётся на странице и в черновике браузера).
"""

import contextlib
import json
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.utils import timezone

MAX_BODY = 2 * 1024 * 1024  # больше — не храним тело, только факт
SKIP_STATUS = {401, 423}
SKIP_PATHS = ("/api/core/auth/", "/api/core/me/pin/")


class RejectedWriteMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]):
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        watch = (
            request.method not in ("GET", "HEAD", "OPTIONS")
            and request.path.startswith("/api/")
            and not request.path.startswith(SKIP_PATHS)
        )
        body = _read_body(request) if watch else None
        response = self.get_response(request)
        if watch and response.status_code >= 400 and response.status_code not in SKIP_STATUS:
            with contextlib.suppress(Exception):  # журнал не должен ломать ответ
                _store(request, response, body)
        return response


def _read_body(request: HttpRequest) -> Any:
    """Тело запроса читается до обработки: потом поток уже прочитан."""
    if (request.content_type or "") != "application/json":
        return {"_note": f"не JSON ({request.content_type or 'без типа'})"}
    raw = request.body
    if len(raw) > MAX_BODY:
        return {"_note": f"слишком большое тело: {len(raw)} байт"}
    try:
        return json.loads(raw or b"null")
    except ValueError:
        return {"_note": "тело не разобрано как JSON"}


def _store(request: HttpRequest, response: HttpResponse, body: Any) -> None:
    from core.models import RejectedWrite

    try:
        answer = json.loads(response.content) if len(response.content) <= MAX_BODY else None
    except (ValueError, AttributeError):
        answer = None
    user = getattr(request, "user", None)
    RejectedWrite.objects.create(
        user=user if user is not None and user.is_authenticated else None,
        method=request.method or "",
        path=request.path[:500],
        status=response.status_code,
        request_body=body,
        response_body=answer,
    )
    keep = timezone.now() - timedelta(days=settings.REJECTED_KEEP_DAYS)
    RejectedWrite.objects.filter(created_at__lt=keep).delete()
