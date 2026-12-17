"""Приём в медкарте открыт у регистратора и у врача одновременно (ADR-029)."""

from datetime import timedelta
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from clients import services as clients
from clients.models import Breed, Client, Pet, Species
from core.models import EditLock
from medical.models import Diagnosis, Prescription, VisitDiagnosis

URL = "/api/medical/visits/"
LOCKS = "/api/core/locks/"


def _client(name: str) -> APIClient:
    client = APIClient()
    # Вход через сессию, как в браузере: так «кто изменил» пишется в историю.
    client.force_login(
        get_user_model().objects.create_superuser(username=name, password="x", last_name=name)
    )
    return client


@pytest.fixture
def desk(db: Any) -> APIClient:
    return _client("Петрова")


@pytest.fixture
def doctor(db: Any) -> APIClient:
    return _client("Иванов")


@pytest.fixture
def visit(desk: APIClient) -> dict[str, Any]:
    owner = clients.save_client(Client(last_name="Сидоров"))
    cats = Species.objects.get(name="Кошки")
    pet = clients.save_pet(
        Pet(
            owner=owner,
            name="Барсик",
            species=cats,
            breed=Breed.objects.get(name="Метис", species=cats),
        )
    )
    return desk.post(URL, {"pet": str(pet.pk)}, format="json").json()


def _patch(client: APIClient, visit: dict[str, Any], tab: str, changes: dict[str, Any],
           original: dict[str, Any]) -> Any:  # fmt: skip
    body = {"base_version": visit["version"], "changes": changes, "original": original, "tab": tab}
    return client.patch(f"{URL}{visit['id']}/", body, format="json")


def _lock(client: APIClient, visit: dict[str, Any], tab: str, action: str) -> Any:
    body = {"model": "medical.visit", "id": visit["id"], "tab": tab, "action": action}
    return client.post(LOCKS, body, format="json")


def test_desk_and_doctor_on_one_visit_nothing_is_lost(
    desk: APIClient, doctor: APIClient, visit: dict[str, Any]
) -> None:
    """Регистратор завёл приём, внёс вес и ушёл в соседнюю вкладку к следующему клиенту.
    Врач в кабинете открыл тот же приём и пишет. Регистратор возвращается и правит цель —
    его вкладка помнит старую версию. Итог: текст врача и вес регистратора на месте."""
    first = _patch(desk, visit, "desk", {"weight": "4.200"}, {"weight": None})
    _lock(desk, visit, "desk", "release")  # вкладка ушла в фон

    opened = doctor.get(f"{URL}{visit['id']}/").json()
    by_doctor = _patch(
        doctor, opened, "cab", {"treatment_html": "<p>Осмотр</p>"}, {"treatment_html": ""}
    )
    busy = _patch(desk, first.json(), "desk", {"temperature": "38.5"}, {"temperature": None})
    _lock(doctor, visit, "cab", "release")  # врач закрыл приём
    later = _patch(desk, first.json(), "desk", {"temperature": "38.5"}, {"temperature": None})

    assert first.status_code == 200 and by_doctor.status_code == 200
    assert busy.status_code == 423 and "Иванов" in busy.json()["detail"]
    assert later.status_code == 200
    saved = later.json()
    assert (saved["weight"], saved["temperature"], saved["treatment_html"]) == (
        "4.200", "38.5", "<p>Осмотр</p>"
    )  # fmt: skip


def test_stale_tab_cannot_return_old_text(
    desk: APIClient, doctor: APIClient, visit: dict[str, Any]
) -> None:
    """Старая вкладка регистратора с пустым текстом не затирает текст врача."""
    _patch(doctor, visit, "cab", {"treatment_html": "<p>Осмотр</p>"}, {"treatment_html": ""})
    _lock(doctor, visit, "cab", "release")

    stale = _patch(desk, visit, "desk", {"treatment_html": "<p>Жалобы</p>"}, {"treatment_html": ""})

    assert stale.status_code == 409
    assert stale.json()["conflicts"]["treatment_html"]["theirs"] == "<p>Осмотр</p>"


def test_forgotten_tab_lets_the_doctor_in(
    desk: APIClient, doctor: APIClient, visit: dict[str, Any]
) -> None:
    _patch(desk, visit, "desk", {"weight": "4"}, {"weight": None})
    EditLock.objects.update(heartbeat_at=timezone.now() - timedelta(minutes=3))

    response = _lock(doctor, visit, "cab", "acquire")

    assert response.status_code == 200 and response.json()["mine"]


def test_request_and_handover(desk: APIClient, doctor: APIClient, visit: dict[str, Any]) -> None:
    _lock(desk, visit, "desk", "acquire")
    _lock(doctor, visit, "cab", "request")
    status = _lock(desk, visit, "desk", "status").json()
    _lock(desk, visit, "desk", "handover")

    assert status["requested_by"] == "Иванов"
    assert _lock(doctor, visit, "cab", "acquire").json()["mine"]


def test_unchanged_diagnoses_and_prescriptions_are_not_rewritten(
    desk: APIClient, visit: dict[str, Any]
) -> None:
    diagnosis = Diagnosis.objects.get(name="Цистит")
    rows = [{"drug_name": "Канефрон", "dose": "1 таб.", "route": "oral"},
            {"drug_name": "Но-шпа", "dose": "0,5 мл", "route": "im"}]  # fmt: skip
    url = f"{URL}{visit['id']}/"
    desk.patch(
        url,
        {"diagnoses": [{"diagnosis": str(diagnosis.pk), "kind": "preliminary"}], "tab": "d"},
        format="json",
    )
    desk.put(f"{url}prescriptions/", {"rows": rows, "tab": "d"}, format="json")
    kept = Prescription.objects.get(drug_name="Канефрон")

    desk.patch(url, {"weight": "5", "diagnoses": [{"diagnosis": str(diagnosis.pk), "kind": "preliminary"}],
                     "tab": "d"}, format="json")  # fmt: skip
    desk.put(
        f"{url}prescriptions/",
        {"rows": [rows[0], {**rows[1], "dose": "1 мл"}], "tab": "d"},
        format="json",
    )

    assert VisitDiagnosis.history.count() == 1  # диагноз записан один раз, не переписывался
    assert Prescription.objects.get(drug_name="Канефрон").pk == kept.pk
    assert Prescription.objects.get(drug_name="Но-шпа").dose == "1 мл"


def test_history_shows_who_changed_what(
    desk: APIClient, doctor: APIClient, visit: dict[str, Any]
) -> None:
    _patch(desk, visit, "desk", {"treatment_html": "<p>Жалобы</p>"}, {"treatment_html": ""})
    _lock(desk, visit, "desk", "release")
    fresh = doctor.get(f"{URL}{visit['id']}/").json()
    _patch(
        doctor,
        fresh,
        "cab",
        {"treatment_html": "<p>Осмотр</p>"},
        {"treatment_html": "<p>Жалобы</p>"},
    )

    history = doctor.get(f"/api/core/history/?model=medical.visit&id={visit['id']}").json()

    last = history[0]
    assert last["user"] == "Иванов"
    assert last["changes"] == [{"field": "treatment_html", "label": "описание лечения",
                                "old": "<p>Жалобы</p>", "new": "<p>Осмотр</p>"}]  # fmt: skip
