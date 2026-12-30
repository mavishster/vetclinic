"""Пересмотр цен (ADR-030): правила наценки, что требует внимания, применение, напоминание."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.utils import timezone
from rest_framework.test import APIClient

from catalog import services as catalog
from catalog.models import Item, ItemGroup, Kind, Unit
from core import services as core
from inventory import pricing, services
from inventory.models import StockDocument, StockLine, Warehouse

D = Decimal
User = get_user_model()


@pytest.fixture
def ampoules(db):
    """Ампулы по 2 мл, в упаковке 10; продаётся ампула за 200."""
    ml, amp, pack = (
        Unit.objects.get(name="мл"),
        Unit.objects.get(name="амп."),
        Unit.objects.get(name="упак."),
    )
    return catalog.save_item(
        Item(
            kind=Kind.GOODS,
            name="Комбилипен амп. 2 мл",
            group=ItemGroup.objects.get(name="Препараты"),
            base_unit=ml,
        ),
        [
            {"unit": ml, "for_sale": False},
            {"unit": amp, "ratio": D("2"), "price": D("200")},
            {"unit": pack, "ratio": D("20"), "for_sale": False},
        ],
    )


def receipt(item, price, execute=True, days_ago=0, unit="упак."):
    document = services.save_document(
        StockDocument(
            kind="receipt",
            warehouse=Warehouse.objects.get(name="Основной склад"),
            date=timezone.now() - timedelta(days=days_ago),
        ),
        [
            {
                "item_unit": item.units.get(unit__name=unit),
                "quantity": D("5"),
                "price": D(str(price)),
            }
        ],
    )
    return core.execute_document(document) if execute else document


def row_of(rows, item):
    return next(r for r in rows if r["item"] == str(item.pk))


def unit_row(row, name):
    return next(u for u in row["units"] if u["unit"] == name)


def keep(row, pack_cost=None):
    return {
        "item": row["item"],
        "line": row["line"],
        "pack_cost": pack_cost or row["pack_cost"],
        "prices": [],
    }


def set_price(row, name, price, **extra):
    unit = unit_row(row, name)
    return {
        **keep(row),
        "prices": [{"item_unit": unit["id"], "price": price, "was": unit["price"]}],
        **extra,
    }


@pytest.mark.parametrize(
    ("cost", "percent"), [("199.99", 100), ("200", 90), ("499.99", 90), ("500", 80), ("9000", 80)]
)
def test_markup_steps_by_pack_cost(db, cost, percent) -> None:
    assert pricing.markup_for(D(cost), pricing.get_settings()) == percent


@pytest.mark.parametrize(
    ("value", "result"),
    [("111.6", "120"), ("120", "120"), ("41.8", "42"), ("9.96", "10"), ("0.041", "0.05")],
)
def test_price_is_rounded_up_and_small_prices_not_inflated(value, result) -> None:
    assert pricing.round_up(D(value), D("10")) == D(result)


def test_ampoule_price_comes_from_pack(ampoules) -> None:
    receipt(ampoules, 620)
    row = row_of(pricing.review(), ampoules)

    assert (row["pack"], row["pack_cost"], row["markup"]) == ("упак.", D("620"), D("80"))
    assert unit_row(row, "упак.")["suggested"] == D("1120")  # 620 × 1,8 = 1116
    assert unit_row(row, "амп.")["suggested"] == D("120")  # 62 × 1,8 = 111,6


def test_part_surcharge_and_minimum_price(ampoules) -> None:
    receipt(ampoules, 100)
    pricing.save_settings({"part_percent": "10", "min_prices": [{"unit": "амп.", "price": "50"}]})
    row = row_of(pricing.review(), ampoules)

    assert unit_row(row, "упак.")["suggested"] == D("200")  # целой упаковке надбавки нет
    assert unit_row(row, "мл")["suggested"] == D("11")  # 5 × 2 × 1,1
    assert unit_row(row, "амп.")["suggested"] == D("50")  # 22 < минимума 50


def test_price_in_card_never_changes_by_itself(ampoules) -> None:
    receipt(ampoules, 620)
    receipt(ampoules, 900)
    pricing.review()
    assert ampoules.units.get(unit__name="амп.").price == D("200")


def test_reviewed_item_returns_only_when_cost_changes(ampoules) -> None:
    receipt(ampoules, 620, days_ago=30)
    row = row_of(pricing.review(), ampoules)
    assert row["needs_review"]
    pricing.apply([keep(row)])
    assert not row_of(pricing.review(), ampoules)["needs_review"]

    receipt(ampoules, 630, days_ago=20)  # +1,6 % — меньше порога 5 %
    assert not row_of(pricing.review(), ampoules)["needs_review"]
    receipt(ampoules, 700, days_ago=10)  # +12,9 % от пересмотренной
    row = row_of(pricing.review(), ampoules)
    assert row["needs_review"]
    assert (row["reviewed_cost"], row["change_percent"]) == (D("620"), D("12.9"))


def test_slow_growth_below_threshold_is_not_lost(ampoules) -> None:
    """Сравниваем с пересмотренной закупкой, а не с прошлой поставкой: 3 + 3 % — уже заметно."""
    receipt(ampoules, 100, days_ago=30)
    pricing.apply([keep(row_of(pricing.review(), ampoules))])
    receipt(ampoules, 103, days_ago=20)
    receipt(ampoules, 106, days_ago=10)
    assert row_of(pricing.review(), ampoules)["needs_review"]


def test_price_from_regular_cost_when_delivery_was_discounted(ampoules) -> None:
    """Поставка со скидкой: цену считаем от обычной закупки — следующая по ней вопросов не вызовет."""
    receipt(ampoules, 620, days_ago=30)
    row = row_of(pricing.review(), ampoules)
    result = pricing.calculate(ampoules.pk, "700")
    assert next(u for u in result["units"] if u["unit"] == "амп.")["suggested"] == D("130")
    pricing.apply([set_price(row, "амп.", "130", pack_cost="700")])

    assert not row_of(pricing.review(), ampoules)["needs_review"]
    receipt(ampoules, 700)
    assert not row_of(pricing.review(), ampoules)["needs_review"]
    # Себестоимость для прибыли — фактическая, со скидкой.
    assert StockLine.objects.get(price=D("620")).batch.cost_per_base == D("31.00")


def test_apply_changes_only_selected_units_and_keeps_history(ampoules) -> None:
    receipt(ampoules, 620)
    changed = pricing.apply([set_price(row_of(pricing.review(), ampoules), "амп.", "120")])

    assert changed == 1
    assert ampoules.units.get(unit__name="амп.").price == D("120")
    assert ampoules.units.get(unit__name="упак.").price is None
    assert catalog.price_history(ampoules)[0]["price"] == "120.00"


def test_new_price_puts_item_on_sale(ampoules) -> None:
    ampoules.units.update(price=None, for_sale=False)
    Item.objects.filter(pk=ampoules.pk).update(for_sale=False)
    receipt(ampoules, 620)
    row = row_of(pricing.review(), ampoules)
    assert row["no_price"]
    pricing.apply([set_price(row, "амп.", "120")])

    ampoules.refresh_from_db()
    assert ampoules.for_sale
    assert ampoules.units.get(unit__name="амп.").for_sale


def test_price_changed_by_someone_else_is_not_overwritten(ampoules) -> None:
    receipt(ampoules, 620)
    row = row_of(pricing.review(), ampoules)
    catalog.set_prices(
        [{"item_unit": unit_row(row, "амп.")["id"], "price": D("250"), "was": D("200")}]
    )

    with pytest.raises(catalog.CatalogError, match="уже изменил"):
        pricing.apply([set_price(row, "амп.", "120")])
    assert ampoules.units.get(unit__name="амп.").price == D("250")
    assert row_of(pricing.review(), ampoules)["needs_review"]  # отметка тоже отменена


def test_draft_receipt_is_used_and_marked(ampoules) -> None:
    receipt(ampoules, 620, execute=False)
    row = row_of(pricing.review(), ampoules)
    assert row["purchase"]["draft"]
    assert row["pack_cost"] == D("620")


def test_price_below_cost_is_flagged(ampoules) -> None:
    receipt(ampoules, 2100)
    assert unit_row(row_of(pricing.review(), ampoules), "амп.")["below_cost"]


@pytest.mark.parametrize(
    "tiers",
    [
        [],
        [{"up_to": "200", "percent": "100"}],
        [{"up_to": None, "percent": "-5"}],
        [{"up_to": "abc", "percent": "5"}, {"up_to": None, "percent": "5"}],
        [
            {"up_to": "200", "percent": "1"},
            {"up_to": "200", "percent": "2"},
            {"up_to": None, "percent": "5"},
        ],
    ],
)
def test_wrong_tiers_are_rejected(db, tiers) -> None:
    with pytest.raises(pricing.PricingError):
        pricing.save_settings({"tiers": tiers})


def test_tiers_are_sorted(db) -> None:
    rules = pricing.save_settings(
        {
            "tiers": [
                {"up_to": None, "percent": "50"},
                {"up_to": "1000", "percent": "70"},
                {"up_to": "100", "percent": "150"},
            ]
        }
    )
    assert [t["up_to"] for t in rules.tiers] == ["100", "1000", None]


@pytest.fixture
def user(db):
    user = User.objects.create_user("sklad", password="x")
    user.user_permissions.add(Permission.objects.get(codename="manage_prices"))
    return user


def test_reminder_repeats_after_period(ampoules, user) -> None:
    receipt(ampoules, 620)
    assert pricing.alert(user) == {"count": 1, "show": True, "remind_days": 7}
    pricing.snooze(user)
    assert not pricing.alert(user)["show"]
    other = User.objects.create_user("director", password="x")
    assert pricing.alert(other)["show"]  # отложил один — другой видит

    rules = pricing.get_settings()
    rules.snoozed = {str(user.pk): (timezone.now() - timedelta(minutes=1)).isoformat()}
    rules.save()
    assert pricing.alert(user)["show"]


def test_api_needs_special_right(ampoules, user) -> None:
    receipt(ampoules, 620)
    stranger = APIClient()
    stranger.force_authenticate(User.objects.create_user("vrach", password="x"))
    assert stranger.get("/api/inventory/pricing/").status_code == 403
    assert stranger.put("/api/inventory/pricing/settings/", {}, format="json").status_code == 403
    assert stranger.get("/api/inventory/pricing/alert/").status_code == 403

    client = APIClient()
    client.force_authenticate(User.objects.get(pk=user.pk))
    row = row_of(client.get("/api/inventory/pricing/").json(), ampoules)
    unit = unit_row(row, "амп.")
    body = {
        "rows": [
            {
                "item": row["item"],
                "line": row["line"],
                "pack_cost": row["pack_cost"],
                "prices": [
                    {"item_unit": unit["id"], "price": unit["suggested"], "was": unit["price"]}
                ],
            }
        ]
    }
    assert client.post("/api/inventory/pricing/apply/", body, format="json").json() == {
        "changed": 1
    }
    again = client.post("/api/inventory/pricing/apply/", body, format="json")
    assert again.status_code == 400 and "уже изменил" in again.json()["detail"]
    assert (
        client.put("/api/inventory/pricing/settings/", {"rounding": "5"}, format="json").json()[
            "rounding"
        ]
        == "5"
    )
    assert (
        client.post(
            "/api/inventory/pricing/calculate/",
            {"item": row["item"], "pack_cost": "700"},
            format="json",
        ).json()["markup"]
        == "80"
    )


def test_query_count_does_not_grow_with_items(ampoules, django_assert_max_num_queries) -> None:
    receipt(ampoules, 620)
    with django_assert_max_num_queries(9):
        pricing.review()


def test_review_mark_survives_quantity_edit_but_not_price_edit(ampoules) -> None:
    document = receipt(ampoules, 620, execute=False)
    pricing.apply([keep(row_of(pricing.review(), ampoules))])
    line = document.lines.get()

    services.save_lines(
        document, [{"op": "update", "id": line.pk, "version": line.version, "quantity": D("7")}]
    )
    assert not row_of(pricing.review(), ampoules)["needs_review"]
    line.refresh_from_db()
    services.save_lines(
        document, [{"op": "update", "id": line.pk, "version": line.version, "price": D("800")}]
    )
    assert row_of(pricing.review(), ampoules)["needs_review"]


def sold_out(item):
    """Списать весь остаток товара."""
    warehouse = Warehouse.objects.get(name="Основной склад")
    services.write_off(
        [{"item": item, "qty_base": services.available(item, warehouse), "warehouse": warehouse}],
        source=receipt_stub(),
    )


def receipt_stub():
    return services.save_document(
        StockDocument(kind="write_off", warehouse=Warehouse.objects.get(name="Основной склад"))
    )


def test_price_from_most_expensive_purchase_still_in_stock(ampoules) -> None:
    """Два поставщика, цена продажи одна: считаем от дорогой, пока она есть на складе."""
    receipt(ampoules, 700, days_ago=20)
    receipt(ampoules, 620, days_ago=10)
    row = row_of(pricing.review(), ampoules)
    assert row["pack_cost"] == D("700")
    assert [p["pack_cost"] for p in row["other_purchases"]] == [D("620")]

    sold_out(ampoules)
    row = row_of(pricing.review(), ampoules)
    assert (row["pack_cost"], row["other_purchases"]) == (D("620"), [])  # дорогая закончилась


def test_all_goods_are_listed_even_without_purchase(ampoules) -> None:
    row = row_of(pricing.review(), ampoules)
    assert (row["purchase"], row["pack_cost"], row["needs_review"]) == (None, None, False)
    assert unit_row(row, "амп.")["suggested"] is None
    pricing.apply(
        [
            {
                "item": row["item"],
                "line": None,
                "prices": [
                    {"item_unit": unit_row(row, "амп.")["id"], "price": "210", "was": "200.00"}
                ],
            }
        ]
    )
    assert ampoules.units.get(unit__name="амп.").price == D("210")


def test_zero_price_means_no_price_and_needs_attention(ampoules) -> None:
    ampoules.units.filter(unit__name="амп.").update(price=D("0"))
    row = row_of(pricing.review(), ampoules)
    assert row["no_price"] and row["needs_review"]
    assert unit_row(row, "амп.")["price"] is None

    pricing.apply([{"item": row["item"], "line": None, "not_sold": True, "prices": []}])
    assert not row_of(pricing.review(), ampoules)["needs_review"]


def test_zero_price_can_be_replaced(ampoules) -> None:
    """В списке у 0 сом — «нет цены» (was пусто): замена не считается чужой правкой."""
    ampoules.units.filter(unit__name="амп.").update(price=D("0"))
    pricing.apply([set_price(row_of(pricing.review(), ampoules), "амп.", "120", line=None)])
    assert ampoules.units.get(unit__name="амп.").price == D("120")


def test_only_units_on_sale_are_offered(ampoules) -> None:
    row = row_of(pricing.review(), ampoules)
    assert [u["unit"] for u in row["units"] if u["active"]] == ["амп."]
    ampoules.units.update(price=None, for_sale=False)  # новый товар: упаковка и штука, но не мл
    row = row_of(pricing.review(), ampoules)
    assert [u["unit"] for u in row["units"] if u["active"]] == ["упак.", "амп."]


def test_part_price_follows_pack_price(ampoules) -> None:
    amp, ml = ampoules.units.get(unit__name="амп."), ampoules.units.get(unit__name="мл")
    assert pricing.split_price(ampoules.pk, "1300") == {str(amp.pk): D("130"), str(ml.pk): D("70")}


def test_receipts_list_and_goods_of_one_receipt(ampoules) -> None:
    document = receipt(ampoules, 620, execute=False)
    StockDocument.objects.filter(pk=document.pk).update(supplier_number="31010")
    listed = pricing.receipts()
    assert [(d["number"], d["items"], d["draft"]) for d in listed] == [("31010", 1, True)]
    assert [r["item"] for r in pricing.review(document.pk)] == [str(ampoules.pk)]


def test_reminder_counts_only_purchases(ampoules, user) -> None:
    """Товары без цены есть в списке, но значок в шапке из-за них не горит вечно."""
    ampoules.units.update(price=None, for_sale=False)
    assert row_of(pricing.review(), ampoules)["needs_review"]
    assert pricing.alert(user)["count"] == 0
