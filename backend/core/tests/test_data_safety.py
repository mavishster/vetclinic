"""Сохранность введённых данных (ADR-029): версии, строки, блокировки, журнал отклонённых."""

from datetime import timedelta
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core import locks, versioning
from core.lines import sync_lines
from core.models import EditLock, RejectedWrite
from core.tests.testapp.models import SampleDocument, SampleLine

# --- Объединение правок по полям ----------------------------------------------------


def test_other_field_changed_by_colleague_is_not_a_conflict() -> None:
    current = {"phone": "111", "address": "Новая 1"}  # коллега поменял адрес
    original = {"phone": "111"}
    assert versioning.find_conflicts(current, original, {"phone": "222"}) == {}


def test_same_field_changed_differently_is_a_conflict() -> None:
    current = {"phone": "333"}  # коллега поменял телефон на 333
    conflicts = versioning.find_conflicts(current, {"phone": "111"}, {"phone": "222"})
    assert conflicts == {"phone": {"mine": "222", "theirs": "333", "was": "111"}}


def test_same_change_by_both_is_not_a_conflict() -> None:
    assert versioning.find_conflicts({"w": "5.000"}, {"w": "4"}, {"w": "5"}) == {}


def test_empty_values_are_equal() -> None:
    assert versioning.find_conflicts({"note": None}, {"note": ""}, {"note": "x"}) == {}


# --- Строки по операциям ------------------------------------------------------------


def _build(data: dict[str, Any], line: Any) -> SampleLine:
    if int(data.get("quantity") or 0) < 0:
        raise ValueError("Количество не может быть отрицательным.")
    return SampleLine(name=data["name"], quantity=data.get("quantity", 1))


@pytest.fixture
def document(db: Any) -> SampleDocument:
    doc = SampleDocument.objects.create()
    sync_lines(doc, "lines", [{"op": "add", "name": "А", "quantity": 1},
                              {"op": "add", "name": "Б", "quantity": 2}], _build, ["name", "quantity"])  # fmt: skip
    return doc


def test_add_update_delete_touch_only_their_lines(document: SampleDocument) -> None:
    a, b = document.lines.all()
    result = sync_lines(
        document, "lines",
        [{"op": "update", "id": a.pk, "version": 1, "quantity": 5},
         {"op": "delete", "id": b.pk, "version": 1},
         {"op": "add", "key": "tmp-1", "name": "В"}],
        _build, ["name", "quantity"],
    )  # fmt: skip

    lines = list(document.lines.all())
    assert [(x.name, x.quantity, x.version) for x in lines] == [("А", 5, 2), ("В", 1, 1)]
    assert lines[0].pk == a.pk  # id строки не меняется
    assert result["keys"] == {"tmp-1": lines[1].pk} and result["conflicts"] == []
    assert lines[1].position == 2  # новая — в конец


def test_line_changed_by_colleague_is_not_overwritten(document: SampleDocument) -> None:
    a = document.lines.first()
    assert a is not None
    sync_lines(document, "lines", [{"op": "update", "id": a.pk, "version": 1, "quantity": 7}],
               _build, ["name", "quantity"])  # коллега  # fmt: skip
    result = sync_lines(document, "lines", [{"op": "update", "id": a.pk, "version": 1, "quantity": 3}],
                        _build, ["name", "quantity"])  # устаревшая вкладка  # fmt: skip

    a.refresh_from_db()
    assert a.quantity == 7
    assert result["conflicts"] == [{"id": a.pk, "op": "update", "reason": "changed"}]


def test_deleted_line_is_reported_not_recreated(document: SampleDocument) -> None:
    a = document.lines.first()
    assert a is not None
    a.delete()
    result = sync_lines(document, "lines", [{"op": "update", "id": a.pk, "version": 1, "quantity": 3}],
                        _build, ["name", "quantity"])  # fmt: skip
    assert result["conflicts"][0]["reason"] == "deleted"
    assert document.lines.count() == 1


def test_every_line_change_is_in_history(document: SampleDocument) -> None:
    a = document.lines.first()
    assert a is not None
    sync_lines(document, "lines", [{"op": "update", "id": a.pk, "version": 1, "quantity": 9}],
               _build, ["name", "quantity"])  # fmt: skip
    sync_lines(document, "lines", [{"op": "delete", "id": a.pk, "version": 2}], _build, ["name"])

    history = list(SampleLine.history.filter(id=a.pk).order_by("history_date"))
    assert [(h.history_type, h.quantity) for h in history] == [("+", 1), ("~", 9), ("-", 9)]


# --- Блокировка правки --------------------------------------------------------------


@pytest.fixture
def users(db: Any) -> tuple[Any, Any]:
    model = get_user_model()
    return (
        model.objects.create_user(username="doctor", last_name="Иванов"),
        model.objects.create_user(username="desk", last_name="Петрова"),
    )


def test_second_person_cannot_take_a_live_lock(document: SampleDocument, users: Any) -> None:
    doctor, desk = users
    locks.acquire(document, doctor, "tab-d")
    with pytest.raises(locks.LockError, match="Иванов"):
        locks.acquire(document, desk, "tab-r")


def test_own_lock_moves_to_the_new_tab(document: SampleDocument, users: Any) -> None:
    """Вкладка закрылась или зависла — сотрудник продолжает в новой, а старая теряет право."""
    doctor, _ = users
    locks.acquire(document, doctor, "tab-1")
    locks.acquire(document, doctor, "tab-2")
    assert locks.info(document, doctor, "tab-2")["mine"]
    assert not locks.info(document, doctor, "tab-1")["mine"]


@override_settings(LOCK_IDLE_SECONDS=120)
def test_forgotten_tab_does_not_hold_the_record(document: SampleDocument, users: Any) -> None:
    doctor, desk = users
    locks.acquire(document, desk, "tab-r")
    EditLock.objects.update(heartbeat_at=timezone.now() - timedelta(seconds=121))

    locks.acquire(document, doctor, "tab-d")

    assert locks.current(document).user == doctor  # type: ignore[union-attr]


def test_release_and_handover_free_the_record(document: SampleDocument, users: Any) -> None:
    doctor, desk = users
    locks.acquire(document, desk, "tab-r")
    locks.request_edit(document, doctor)
    assert locks.info(document, desk, "tab-r")["requested_by"] == str(doctor)

    locks.handover(document, desk, "tab-r")
    locks.acquire(document, doctor, "tab-d")
    locks.release(document, doctor, "tab-d")

    assert locks.current(document) is None


def test_force_release_needs_special_right(document: SampleDocument, users: Any) -> None:
    doctor, desk = users
    locks.acquire(document, desk, "tab-r")
    with pytest.raises(PermissionError):
        locks.force_release(document, doctor, "1234")
    assert locks.current(document) is not None


# --- Журнал отклонённых сохранений ---------------------------------------------------


def test_rejected_save_is_kept_with_its_data(db: Any) -> None:
    client = APIClient()
    user = get_user_model().objects.create_superuser(username="a", password="x")
    client.force_authenticate(user)

    response = client.post(
        "/api/inventory/documents/", {"kind": "inventory", "lines": [{"x": 1}]}, format="json"
    )

    assert response.status_code == 400
    stored = RejectedWrite.objects.get()
    assert stored.path == "/api/inventory/documents/" and stored.user == user
    assert stored.request_body == {"kind": "inventory", "lines": [{"x": 1}]}


def test_old_rejected_saves_are_cleaned(db: Any) -> None:
    old = RejectedWrite.objects.create(method="POST", path="/api/x/", status=400)
    RejectedWrite.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=31))
    client = APIClient()
    client.force_authenticate(get_user_model().objects.create_superuser(username="a", password="x"))

    client.post("/api/inventory/documents/", {}, format="json")

    assert not RejectedWrite.objects.filter(pk=old.pk).exists()
    assert RejectedWrite.objects.count() == 1


def test_successful_and_read_requests_are_not_logged(db: Any) -> None:
    client = APIClient()
    client.force_authenticate(get_user_model().objects.create_superuser(username="a", password="x"))
    client.get("/api/inventory/documents/")
    assert RejectedWrite.objects.count() == 0
