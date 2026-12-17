"""Блокировка правки (ADR-029): запись правит один человек за раз.

Держится, только пока человек вводит:
- страница берёт блокировку при первом нажатии клавиши (acquire) и подаёт сигнал,
  пока ввод идёт (heartbeat);
- отпускает после сохранения, когда вкладка ушла в фон или запись закрыта (release);
- без сигнала дольше settings.LOCK_IDLE_SECONDS блокировка протухает сама —
  забытая открытая вкладка никого не держит.

Второй сотрудник видит, кто вводит, и может попросить правку (request) — держащий
передаёт её одним нажатием (handover). Снять чужую блокировку силой — особое право
core.force_unlock и ПИН (ADR-014).

Блокировка — не замок от всего на свете: сервис сохранения записи сам вызывает
require_lock(). Остальные модули о ней не знают.
"""

from datetime import timedelta
from typing import Any, TypedDict

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.db import models, transaction
from django.utils import timezone

from core.models import EditLock, User


class LockError(Exception):
    """Запись сейчас правит другой. Текст — для пользователя."""

    def __init__(self, lock: EditLock):
        self.lock = lock
        super().__init__(f"Сейчас вносит изменения {lock.user}. Попросите правку или подождите.")


class LockInfo(TypedDict):
    held: bool  # кто-то сейчас вводит
    mine: bool  # это я, в этой вкладке
    user: str
    user_id: str | None
    since: Any
    requested_by: str


def _alive_after() -> Any:
    return timezone.now() - timedelta(seconds=settings.LOCK_IDLE_SECONDS)


def _key(obj: models.Model) -> dict[str, Any]:
    return {"content_type": ContentType.objects.get_for_model(obj), "object_id": obj.pk}


def _alive(lock: EditLock | None) -> bool:
    return lock is not None and lock.heartbeat_at > _alive_after()


def current(obj: models.Model) -> EditLock | None:
    """Живая блокировка записи или None."""
    lock = EditLock.objects.select_related("user", "requested_by").filter(**_key(obj)).first()
    return lock if _alive(lock) else None


def info(obj: models.Model, user: User, tab: str) -> LockInfo:
    lock = current(obj)
    return {
        "held": lock is not None,
        "mine": lock is not None and lock.user_id == user.pk and lock.tab == tab,
        "user": str(lock.user) if lock else "",
        "user_id": str(lock.user_id) if lock else None,
        "since": lock.acquired_at if lock else None,
        "requested_by": str(lock.requested_by) if lock and lock.requested_by else "",
    }


@transaction.atomic
def acquire(obj: models.Model, user: User, tab: str) -> EditLock:
    """Взять блокировку (или продлить свою). Занята живой чужой — LockError."""
    now = timezone.now()
    key = _key(obj)
    EditLock.objects.get_or_create(
        **key, defaults={"user": user, "tab": tab, "acquired_at": now, "heartbeat_at": now}
    )
    lock = EditLock.objects.select_for_update().select_related("user").get(**key)
    if lock.user_id == user.pk and lock.tab == tab:
        lock.heartbeat_at = now
        lock.save(update_fields=["heartbeat_at"])
        return lock
    # Своя блокировка из другой вкладки (закрылась, зависла) переходит сразу: старая
    # вкладка всё равно не затрёт новое — её сохранение не пройдёт проверку версии.
    if _alive(lock) and lock.user_id != user.pk:
        raise LockError(lock)
    lock.user, lock.tab = user, tab
    lock.acquired_at = lock.heartbeat_at = now
    lock.requested_by = None
    lock.save()
    return lock


def heartbeat(obj: models.Model, user: User, tab: str) -> EditLock:
    """Сигнал «я ввожу». Если блокировку успели забрать — LockError."""
    return acquire(obj, user, tab)


def release(obj: models.Model, user: User, tab: str) -> None:
    """Отпустить свою блокировку (чужую не трогает)."""
    EditLock.objects.filter(**_key(obj), user=user, tab=tab).delete()


def require_lock(obj: models.Model, user: User | None, tab: str) -> None:
    """Для сервиса сохранения: сохранять может только держащий блокировку.

    Свободную блокировку берёт сам (сохранение без предварительного захвата —
    например, первое автосохранение). Занятую другим — LockError.
    """
    if user is None:
        return  # фоновая задача, скрипт — не интерактивная правка
    acquire(obj, user, tab)


@transaction.atomic
def request_edit(obj: models.Model, user: User) -> EditLock | None:
    """Попросить правку у того, кто сейчас вводит. Свободна — None (берите сами)."""
    lock = current(obj)
    if lock is None or lock.user_id == user.pk:
        return None
    lock.requested_by = user
    lock.save(update_fields=["requested_by"])
    return lock


@transaction.atomic
def handover(obj: models.Model, user: User, tab: str) -> None:
    """Держащий передаёт правку просящему: блокировка просто освобождается.

    Просящий сразу берёт её своим следующим вводом — так передача не зависит от того,
    в какой вкладке он ждёт.
    """
    lock = EditLock.objects.select_for_update().filter(**_key(obj)).first()
    if lock is None or lock.user_id != user.pk:
        return
    lock.delete()


@transaction.atomic
def force_release(obj: models.Model, user: User, pin: str) -> None:
    """Снять чужую блокировку: особое право и ПИН (ADR-014)."""
    from core import services

    if not user.has_perm("core.force_unlock"):
        raise PermissionError("Нет особого права «Снимать чужую блокировку правки».")
    services.confirm_action(user, pin)
    EditLock.objects.filter(**_key(obj)).delete()
