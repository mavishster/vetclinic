"""Расход препаратов по месяцам (6.14 А): продажи по счетам + выбытие со склада, год к году."""

from datetime import datetime
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.utils import timezone
from rest_framework.test import APIClient

from billing import consumption
from billing import services as billing
from billing.models import Invoice
from catalog import services as catalog
from catalog.models import Item, ItemGroup, Kind, Unit
from clients import services as clients
from clients.models import Client
from core import services as core
from inventory import services as inventory
from inventory.models import StockDocument, Warehouse

D = Decimal
YEAR = timezone.localdate().year


def at(year: int, month: int, day: int = 10):
    return timezone.make_aware(datetime(year, month, day, 12, 0))


@pytest.fixture
def data(db):
    drugs = ItemGroup.objects.get(name="Препараты")
    tab, pack = Unit.objects.get(name="таб."), Unit.objects.get(name="упак.")
    holly = catalog.save_item(
        Item(kind=Kind.GOODS, name="Холликалм", group=drugs, base_unit=tab),
        [{"unit": tab, "price": D("90")}, {"unit": pack, "ratio": D("10"), "price": D("800")}],
    )
    visit = catalog.save_item(
        Item(kind=Kind.SERVICE, name="Приём", group=ItemGroup.objects.get(name="Приём и консультации"),
             base_unit=Unit.objects.get(name="усл.")),
        [{"unit": Unit.objects.get(name="усл."), "price": D("1000")}],
    )  # fmt: skip
    doctor = get_user_model().objects.create_user(username="doc", password="x")
    client = clients.save_client(Client(last_name="Петров"))

    def sell(when, lines, who=None):
        core.execute_document(
            billing.save_invoice(Invoice(client=client, date=when, doctor=who), lines)
        )

    p, t = holly.units.get(unit__name="упак."), holly.units.get(unit__name="таб.")
    sell(
        at(YEAR, 3),
        [
            {"item_unit": p, "quantity": D("1")},
            {"item_unit": visit.units.get(), "quantity": D("1")},
        ],
        doctor,
    )
    sell(at(YEAR, 5), [{"item_unit": t, "quantity": D("4")}])
    sell(at(YEAR - 1, 3), [{"item_unit": p, "quantity": D("1")}])  # год назад
    # Склад: приход 20 таб., списание 3 таб. (просрочка) — сегодня.
    main = Warehouse.objects.get(name="Основной склад")
    core.execute_document(
        inventory.save_document(
            StockDocument(kind=StockDocument.Kind.RECEIPT, warehouse=main),
            [{"item_unit": t, "quantity": D("20"), "price": D("50")}],
        )
    )
    core.execute_document(inventory.save_document(
        StockDocument(kind=StockDocument.Kind.WRITE_OFF, warehouse=main, reason="просрочка"),
        [{"item_unit": t, "quantity": D("3")}]))  # fmt: skip
    return {"holly": holly, "doctor": doctor}


def test_months_total_previous_year_and_paths(data) -> None:
    rep = consumption.report(YEAR, {})
    [row] = rep["rows"]  # услуга «Приём» не товар — в расход не попадает
    assert row["name"] == "Холликалм"
    months = [D(m) for m in row["months"]]
    assert months[2] == D("10") and months[4] == D("4")
    assert months[timezone.localdate().month - 1] >= D("3")  # списание в этом месяце
    assert row["total"] == D("17") and row["prev_total"] == D("10") and row["change"] == 70
    assert row["paths"] == {"sale": D("14"), "write_off": D("3")}
    assert row["amount"] == D("1160")  # 800 + 4 × 90
    assert row["total_text"] == "17 таб. (1 упак. 7 таб.)"


def test_filters_path_doctor_search(data) -> None:
    sale_only = consumption.report(YEAR, {"path": "sale"})["rows"][0]
    assert sale_only["total"] == D("14") and "write_off" not in sale_only["paths"]
    off = consumption.report(YEAR, {"path": "write_off"})["rows"][0]
    assert off["total"] == D("3") and off["amount"] == D("0")
    by_doctor = consumption.report(YEAR, {"doctor": str(data["doctor"].pk)})["rows"][0]
    assert by_doctor["total"] == D("10")  # врач есть только у мартовского счёта
    assert consumption.report(YEAR, {"search": "синулокс"})["rows"] == []


def test_api_and_excel(data) -> None:
    user = get_user_model().objects.create_user(username="boss", password="x")
    user.user_permissions.add(
        Permission.objects.get(codename="view_invoice"),
        Permission.objects.get(codename="view_reportsaccess"),
    )
    api = APIClient()
    api.force_authenticate(user)
    resp = api.get("/api/billing/reports/consumption/", {"year": YEAR})
    assert resp.status_code == 200
    assert resp.data["rows"][0]["name"] == "Холликалм" and resp.data["rows"][0]["cost"] is None
    assert len(resp.data["month_amount"]) == 12
    xlsx = api.get("/api/billing/reports/consumption/", {"year": YEAR, "export": "xlsx"})
    assert xlsx.status_code == 200 and xlsx["Content-Type"].startswith("application/vnd")
    assert api.get("/api/billing/reports/consumption/", {"year": "abc"}).status_code == 400
