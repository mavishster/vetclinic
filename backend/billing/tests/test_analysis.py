"""Анализ продаж (ADR-027): «сколько Холликалма ушло в счета за ноябрь и в какие счета»."""

from datetime import date, datetime
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from billing import analysis
from billing import services as billing
from billing.models import Invoice
from catalog import services as catalog
from catalog.models import Item, ItemGroup, Kind, Unit
from clients import services as clients
from clients.models import Client
from core import services as core

D = Decimal
NOV = (date(2026, 11, 1), date(2026, 11, 30))


def at(day: int, month: int = 11):
    return timezone.make_aware(datetime(2026, month, day, 12, 0))


@pytest.fixture
def data(db):
    users = get_user_model().objects
    ivanova = users.create_user(
        username="ivanova", password="x", last_name="Иванова", first_name="Анна"
    )
    nurse = users.create_user(username="nurse", password="x")  # без имени — по логину
    drugs = ItemGroup.objects.get(name="Препараты")
    holly = catalog.save_item(
        Item(kind=Kind.GOODS, name="Холликалм", group=drugs, base_unit=Unit.objects.get(name="упак.")),
        [{"unit": Unit.objects.get(name="упак."), "price": D("800")},
         {"unit": Unit.objects.get(name="таб."), "ratio": D("0.1"), "price": D("90")}],
    )  # fmt: skip
    other = catalog.save_item(
        Item(kind=Kind.GOODS, name="Синулокс", group=drugs, base_unit=Unit.objects.get(name="таб.")),
        [{"unit": Unit.objects.get(name="таб."), "price": D("50")}],
    )  # fmt: skip
    visit = catalog.save_item(
        Item(
            kind=Kind.SERVICE,
            name="Приём",
            group=ItemGroup.objects.get(name="Приём и консультации"),
            base_unit=Unit.objects.get(name="усл."),
        ),
        [{"unit": Unit.objects.get(name="усл."), "price": D("1000")}],
    )
    petrov = clients.save_client(Client(last_name="Петров", first_name="Иван"))
    sidorova = clients.save_client(Client(last_name="Сидорова"))
    pack, tablet = holly.units.get(unit__name="упак."), holly.units.get(unit__name="таб.")

    def invoice(client, when, lines, doctor=None):
        doc = billing.save_invoice(Invoice(client=client, date=when, doctor=doctor), lines)
        return core.execute_document(doc)

    first = invoice(
        petrov,
        at(5),
        [
            {"item_unit": pack, "quantity": D("1"), "performer": ivanova.pk},
            {"item_unit": tablet, "quantity": D("3"), "performer": nurse.pk},
            {"item_unit": visit.units.get(), "quantity": D("1"), "performer": ivanova.pk},
        ],
        doctor=ivanova,
    )
    second = invoice(sidorova, at(20), [{"item_unit": pack, "quantity": D("2")}])
    invoice(petrov, at(28, 10), [{"item_unit": pack, "quantity": D("5")}])  # октябрь — не в счёт
    invoice(sidorova, at(21), [{"item_unit": other.units.get(), "quantity": D("4")}])
    draft = billing.save_invoice(
        Invoice(client=petrov, date=at(22)), [{"item_unit": pack, "quantity": D("9")}]
    )
    return {"holly": holly, "first": first, "second": second, "draft": draft, "ivanova": ivanova}


def test_how_much_hollycalm_in_november(data) -> None:
    result = analysis.summary(*NOV, ["item"], {"items": [data["holly"].pk]})

    [row] = result["rows"]
    assert row["labels"] == {"item": "Холликалм"}
    assert row["quantity"] == D("3.3")  # 1 + 2 упак. и 3 таб. (= 0,3 упак.)
    assert row["quantity_text"] == "33 таб. (3 упак. 3 таб.)"
    assert (row["lines"], row["invoices"], row["clients"]) == (3, 2, 2)
    assert row["amount"] == D("800") + D("270") + D("1600")
    assert result["totals"]["invoices"] == 2  # черновик и октябрь не считаются


def test_detail_lists_invoices_with_links(data) -> None:
    key = {"item": str(data["holly"].pk)}

    detail = analysis.detail(*NOV, {}, key)

    assert detail["count"] == 3 and not detail["truncated"]
    numbers = {line["invoice"] for line in detail["lines"]}
    assert numbers == {str(data["first"].pk), str(data["second"].pk)}
    tablets = next(line for line in detail["lines"] if line["unit"] == "таб.")
    assert (tablets["quantity"], tablets["performer"], tablets["client_name"]) == (
        D("3"), "nurse", "Петров Иван",
    )  # fmt: skip


def test_group_by_two_dimensions_and_mixed_items(data) -> None:
    by_group = analysis.summary(*NOV, ["group", "month"], {})
    drugs = next(r for r in by_group["rows"] if r["labels"]["group"] == "Препараты")
    assert drugs["labels"]["month"] == "11.2026"
    assert (
        drugs["quantity"] is None and drugs["positions"] == 2
    )  # упаковки с таблетками не складываются
    assert drugs["invoices"] == 3  # счёт с двумя препаратами — один счёт

    by_performer = analysis.summary(*NOV, ["performer"], {"kind": "goods"})
    labels = {r["labels"]["performer"] for r in by_performer["rows"]}
    assert labels == {"Иванова Анна", "nurse", "— не указан —"}

    by_kind = analysis.summary(*NOV, ["kind"], {"search": "при"})
    assert [r["labels"]["kind"] for r in by_kind["rows"]] == ["услуга"]


def test_month_row_drills_down_to_its_lines(data) -> None:
    rows = analysis.summary(date(2026, 10, 1), date(2026, 11, 30), ["month"], {})["rows"]
    october = next(r for r in rows if r["labels"]["month"] == "10.2026")

    detail = analysis.detail(date(2026, 10, 1), date(2026, 11, 30), {}, october["key"])

    assert detail["count"] == 1 and detail["lines"][0]["quantity"] == D("5")


def test_api_and_excel(data) -> None:
    api = APIClient()
    api.force_authenticate(get_user_model().objects.create_superuser(username="a", password="x"))
    params = {"from": "2026-11-01", "to": "2026-11-30", "group": "item", "search": "холли"}

    summary = api.get("/api/billing/reports/analysis/", params).json()
    key = summary["rows"][0]["key"]
    lines = api.get(
        "/api/billing/reports/analysis/lines/",
        {**params, **{f"key_{k}": v for k, v in key.items()}},
    ).json()
    excel = api.get("/api/billing/reports/analysis/", {**params, "export": "xlsx"})
    excel_lines = api.get(
        "/api/billing/reports/analysis/lines/",
        {**params, "key_item": key["item"], "export": "xlsx"},
    )

    assert summary["rows"][0]["amount"] == "2670.00"
    assert lines["count"] == 3
    assert excel.status_code == 200 and excel_lines.status_code == 200
    assert excel["Content-Type"].startswith("application/vnd.openxmlformats")
