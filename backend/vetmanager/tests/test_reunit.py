"""Смена единицы учёта и исправление неверных коэффициентов (ADR-028).

После переноса из VetManager у части препаратов учёт в упаковках (вскрытая упаковка — дробью),
а у части мелкая единица заведена «наоборот»: «шт. = 50 упак.» вместо «упак. = 50 шт.».
Точный режим объединения пересчитывает каждую единицу по её новому количеству и работает
с одной позицией. Тест на верхнем уровне: задевает счета и склад.
"""

from decimal import Decimal

import pytest

from billing import services as billing
from billing.models import Invoice, InvoiceLine
from catalog import services as catalog
from catalog.models import Item, ItemGroup, ItemUnit, Kind, Unit
from clients import services as clients
from clients.models import Client
from core import services as core
from inventory import services as inventory
from inventory.models import MinStock, StockDocument, Warehouse

D = Decimal


def unit(name):
    return Unit.objects.get_or_create(name=name)[0]


def goods(name, base, units):
    return catalog.save_item(
        Item(
            kind=Kind.GOODS,
            name=name,
            group=ItemGroup.objects.get(name="Препараты"),
            base_unit=unit(base),
        ),
        [{"unit": unit(u), "ratio": D(r), "price": D(p)} for u, r, p in units],
    )


def sell(*lines):
    client = clients.save_client(Client(last_name="Петров"))
    invoice = billing.save_invoice(
        Invoice(client=client), [{"item_unit": u, "quantity": D(q)} for u, q in lines]
    )
    return core.execute_document(invoice)


def count(*lines):
    return inventory.save_document(
        StockDocument(
            kind=StockDocument.Kind.INVENTORY,
            warehouse=Warehouse.objects.get(name="Основной склад"),
        ),
        [{"item_unit": u, "quantity": D(q)} for u, q in lines],
    )


def row(item, name):
    return item.units.get(unit__name=name)


def test_one_item_from_packs_to_tablets(db) -> None:
    """«Вазосан уп. 30 табл.» с одной единицей «упак.» → учёт в таблетках, упаковка = 30 таб."""
    pack = goods("Вазосан 5 мг уп. 30 табл.", "упак.", [("упак.", "1", "2000")])
    invoice = sell((row(pack, "упак."), "2"))
    draft = count((row(pack, "упак."), "3"))
    MinStock.objects.create(
        item=pack, warehouse=Warehouse.objects.get(name="Основной склад"), min_qty=D("1")
    )

    catalog.merge_items(
        pack.pk, [pack.pk], "Вазосан 5 мг", unit("таб.").pk,
        [{"item_unit": row(pack, "упак.").pk, "unit": unit("упак.").pk, "ratio": D("30")}],
        dry_run=False, exact=True,
    )  # fmt: skip

    item = Item.objects.get(pk=pack.pk)
    assert (item.name, item.base_unit.name) == ("Вазосан 5 мг", "таб.")
    assert sorted((u.unit.name, u.ratio, u.for_sale, u.price) for u in item.units.all()) == [
        ("таб.", D("1"), False, None),  # единица учёта заведена, но не продаётся без цены
        ("упак.", D("30"), True, D("2000")),
    ]
    line = InvoiceLine.objects.get(invoice=invoice)
    assert (line.quantity, line.qty_base) == (D("2"), D("60"))
    assert Invoice.objects.get(pk=invoice.pk).total == D("4000")  # суммы не меняются
    assert draft.lines.get().qty_base == D("90")
    assert MinStock.objects.get(item=item).min_qty == D("30")


def test_inverted_ratio_is_fixed(db) -> None:
    """«Ветом 3»: «шт. = 50 упак.» (неверно). Ввод «49 шт.» превращался в 2450 упаковок."""
    vetom = goods(
        "Ветом 3 (Пакет 5 г, упаковка 50 шт.)",
        "упак.",
        [("упак.", "1", "1500"), ("шт.", "50", "30")],
    )
    invoice = sell((row(vetom, "шт."), "2"), (row(vetom, "упак."), "1"))
    draft = count((row(vetom, "шт."), "49"))
    assert draft.lines.get().qty_base == D("2450")  # так было

    catalog.merge_items(
        vetom.pk, [vetom.pk], "Ветом 3 (пакет 5 г)", unit("шт.").pk,
        [
            {"item_unit": row(vetom, "упак.").pk, "unit": unit("упак.").pk, "ratio": D("50")},
            {"item_unit": row(vetom, "шт.").pk, "unit": unit("шт.").pk, "ratio": D("1")},
        ],
        dry_run=False, exact=True,
    )  # fmt: skip

    item = Item.objects.get(pk=vetom.pk)
    assert item.base_unit.name == "шт."
    assert sorted((u.unit.name, u.ratio, u.price) for u in item.units.all()) == [
        ("упак.", D("50"), D("1500")), ("шт.", D("1"), D("30")),
    ]  # fmt: skip
    lines = {line.item_unit.unit.name: line for line in InvoiceLine.objects.filter(invoice=invoice)}
    assert lines["шт."].qty_base == D("2")
    assert lines["упак."].qty_base == D("50")
    assert draft.lines.get().qty_base == D("49")


def test_single_wrong_unit_is_the_bottle(db) -> None:
    """«Декта Форте фл. 10 мл»: единственная единица «мл = 10 фл.» за 300 сом — это флакон."""
    drops = goods("Капли ушные Декта Форте фл. 10мл", "фл.", [("мл", "10", "300")])
    invoice = sell((row(drops, "мл"), "1"))
    plan = [{"item_unit": row(drops, "мл").pk, "unit": unit("фл.").pk, "ratio": D("1")}]

    with pytest.raises(catalog.CatalogError, match="укажите, сколько фл. в одной"):
        catalog.merge_items(drops.pk, [drops.pk], "Декта Форте", unit("фл.").pk, plan, exact=True)

    catalog.merge_items(
        drops.pk, [drops.pk], "Капли ушные Декта Форте, флакон 10 мл", unit("фл.").pk, plan,
        dry_run=False, exact=True, base_factors={drops.pk: D("1")},
    )  # fmt: skip

    item = Item.objects.get(pk=drops.pk)
    assert [(u.unit.name, u.ratio, u.price) for u in item.units.all()] == [
        ("фл.", D("1"), D("300"))
    ]
    assert InvoiceLine.objects.get(invoice=invoice).qty_base == D("1")


def test_extra_units_are_added(db) -> None:
    ampoules = goods("Гентамицин 10 ампул по 2 мл", "амп.", [("амп.", "1", "50")])

    catalog.merge_items(
        ampoules.pk, [ampoules.pk], "Гентамицин 40 мг/мл, ампула 2 мл", unit("амп.").pk,
        [{"item_unit": row(ampoules, "амп.").pk, "unit": unit("амп.").pk, "ratio": D("1")}],
        dry_run=False, exact=True,
        extra_units=[{"unit": unit("упак.").pk, "ratio": D("10"), "for_purchase": True}],
    )  # fmt: skip

    assert sorted((u.unit.name, u.ratio, u.for_purchase) for u in ItemUnit.objects.filter(item=ampoules)) == [
        ("амп.", D("1"), False), ("упак.", D("10"), True),
    ]  # fmt: skip


def test_one_item_needs_exact_mode(db) -> None:
    pack = goods("Вазосан 5 мг уп. 30 табл.", "упак.", [("упак.", "1", "2000")])
    plan = [{"item_unit": row(pack, "упак.").pk, "unit": unit("упак.").pk, "ratio": D("30")}]

    with pytest.raises(catalog.CatalogError, match="хотя бы две"):
        catalog.merge_items(pack.pk, [pack.pk], "Вазосан", unit("таб.").pk, plan)


def test_items_with_stock_are_refused_in_exact_mode_too(db) -> None:
    pack = goods("Вазосан 5 мг уп. 30 табл.", "упак.", [("упак.", "1", "2000")])
    receipt = inventory.save_document(
        StockDocument(
            kind=StockDocument.Kind.RECEIPT, warehouse=Warehouse.objects.get(name="Основной склад")
        ),
        [{"item_unit": row(pack, "упак."), "quantity": D("1"), "price": D("1500")}],
    )
    core.execute_document(receipt)
    plan = [{"item_unit": row(pack, "упак.").pk, "unit": unit("упак.").pk, "ratio": D("30")}]

    with pytest.raises(catalog.CatalogError, match="остатки или движения на складе"):
        catalog.merge_items(pack.pk, [pack.pk], "Вазосан", unit("таб.").pk, plan, exact=True)


def test_checklist_rows_follow_the_merge(db) -> None:
    """Черновик инвентаризации по списку из файла: строки списка помнят позицию и единицу.
    После объединения строка, указывавшая на дубль, должна отмечаться на полке."""
    vial = goods("Тилозин 50 50мл", "упак.", [("упак.", "1", "250")])
    dose = goods("Тилозин 50 1мл", "мл", [("мл", "1", "50")])
    store = Warehouse.objects.get(name="Основной склад")
    draft = inventory.save_document(
        StockDocument(kind=StockDocument.Kind.INVENTORY, warehouse=store), []
    )
    draft.checklist = [
        {"row": 2, "name": "Тилозин 50 мл", "match": "name", "item": str(vial.pk),
         "item_unit": str(row(vial, "упак.").pk), "item_name": vial.name, "unit_name": "упак.",
         "base_unit": "упак.", "ratio": "1", "qty_file": "2", "unit_text": "фл", "candidates": []},
        {"row": 3, "name": "Тилозин 1 мл", "match": "similar", "item": str(dose.pk),
         "item_unit": str(row(dose, "мл").pk), "item_name": dose.name, "unit_name": "мл",
         "base_unit": "мл", "ratio": "1", "qty_file": "5", "unit_text": "мл",
         "candidates": [{"item_unit": str(row(vial, "упак.").pk), "item_name": vial.name, "unit_name": "упак."}]},
    ]  # fmt: skip
    draft.save(update_fields=["checklist"])

    summary = catalog.merge_items(
        dose.pk, [dose.pk, vial.pk], "Тилозин 50 раствор для инъекций", unit("мл").pk,
        [
            {"item_unit": row(dose, "мл").pk, "unit": unit("мл").pk, "ratio": D("1")},
            {"item_unit": row(vial, "упак.").pk, "unit": unit("фл.").pk, "ratio": D("50")},
        ],
        dry_run=False,
    )  # fmt: skip
    assert {"title": "строки списков из файла в черновиках инвентаризации", "count": 2} in summary[
        "changes"
    ]
    draft.refresh_from_db()
    assert inventory.refresh_checklist(draft) == 2

    first, second = draft.checklist
    main = Item.objects.get(pk=dose.pk)
    assert (first["item"], first["item_name"], first["unit_name"], first["ratio"]) == (
        str(main.pk), "Тилозин 50 раствор для инъекций", "фл.", "50",
    )  # fmt: skip
    assert second["candidates"][0]["item_unit"] == first["item_unit"]
    # отметка строки на полке: строка документа из строки списка сохраняется
    ticked = inventory.save_document(
        draft, [{"item_unit": first["item_unit"], "quantity": D("2"), "checklist_row": 2}]
    )
    assert ticked.lines.get().qty_base == D("100")
