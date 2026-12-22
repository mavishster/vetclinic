"""Перенос прививок VetManager (MedicalCards/Vaccinations) в профилактику питомцев."""

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from medical.models import Prevention
from vetmanager import client, services
from vetmanager.tests.test_import import COMBO_ITEMS, MEDICAL_CARDS
from vetmanager.tests.test_import_invoices import base  # noqa: F401 — фикстура

pytestmark = pytest.mark.django_db


def vac(number, date, next_date, good=1, pet=200, card=700, name="Вакцина Нобивак DHPPI"):
    return {"id": number, "name": name, "pet_id": pet, "date": f"{date} 00:00:00",
            "date_nexttime": next_date, "vaccine_id": good, "medcard_id": card,
            "doza_value": "1.0000000000", "vaccine_description": ""}  # fmt: skip


@pytest.fixture
def visits(base):  # noqa: F811
    services.import_visits(MEDICAL_CARDS, COMBO_ITEMS)


def test_vaccinations_become_preventions_last_one_reminds(visits) -> None:
    today = timezone.localdate()
    year_ago, soon = today - timedelta(days=360), today + timedelta(days=5)
    rows = [
        vac(1, (year_ago - timedelta(days=365)).isoformat(), year_ago.isoformat()),
        vac(2, year_ago.isoformat(), soon.isoformat()),
        vac(3, "2020-01-01", "2021-01-01", good=999, name="Вакцина из старого прайса"),
    ]
    result = services.import_preventions(rows)
    assert result.created == 3 and not result.errors

    first, last = (
        Prevention.objects.get(pk=services._link("prevention", n).target_id) for n in ("1", "2")
    )
    assert last.item.name == "Вакцина Нобивак DHPPI" and last.next_date == soon
    assert last.reminder == Prevention.Reminder.ACTIVE  # о ней напомнят
    assert first.reminder == Prevention.Reminder.CLOSED  # её перекрыла следующая
    unknown = Prevention.objects.get(pk=services._link("prevention", "3").target_id)
    assert unknown.item is None and "старого прайса" in unknown.note
    assert unknown.reminder == Prevention.Reminder.CLOSED  # повтор был в 2021 — не напоминать

    again = services.import_preventions(rows)
    assert again.created == 0 and again.skipped == 3


def test_unknown_medcard_reported(visits) -> None:
    result = services.import_preventions([vac(5, "2025-02-02", "2026-02-02", card=123456)])
    assert result.created == 0 and "медкарта не перенесена" in result.errors[0]


def test_command_fetches_per_pet_and_undo(visits, monkeypatch) -> None:
    asked = []
    monkeypatch.setattr(
        client,
        "vaccinations",
        lambda pet: (
            asked.append(pet) or ([vac(7, "2026-03-14", "2027-03-14")] if str(pet) == "200" else [])
        ),
    )
    call_command("vetmanager_preventions")
    assert "200" in [str(p) for p in asked] and Prevention.objects.count() == 1
    call_command("vetmanager_preventions", "--undo")
    assert Prevention.objects.count() == 0
