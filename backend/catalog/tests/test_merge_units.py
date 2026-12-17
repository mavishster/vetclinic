"""Объединение позиций (ADR-026): единицы основной позиции и дублей."""

from decimal import Decimal

import pytest

from catalog import services as catalog
from catalog.models import Item, ItemGroup, ItemUnit, Kind, Unit

D = Decimal


def test_merge_when_units_trade_places(db) -> None:
    """Единица основной позиции становится другой, а её место занимает единица дубля.
    Единицы сохранялись по одной (по возрастанию количества), и база на миг видела две
    одинаковые единицы у одной позиции — IntegrityError, ошибка 500."""
    group = ItemGroup.objects.get(name="Препараты")
    upak = Unit.objects.get(name="упак.")
    box, block = Unit.objects.create(name="коробка"), Unit.objects.create(name="блок")
    main = catalog.save_item(
        Item(kind=Kind.GOODS, name="Основная", group=group, base_unit=upak),
        [{"unit": upak, "price": D("100")}, {"unit": box, "ratio": D("10"), "price": D("900")}],
    )
    dup = catalog.save_item(
        Item(kind=Kind.GOODS, name="Дубль", group=group, base_unit=box),
        [{"unit": box, "price": D("950")}],
    )
    main_pack, main_box = main.units.get(unit=upak), main.units.get(unit=box)

    catalog.merge_items(
        main.pk, [main.pk, dup.pk], "Основная", upak.pk,
        [
            {"item_unit": main_pack.pk, "unit": upak.pk, "ratio": D("1")},
            {"item_unit": main_box.pk, "unit": block.pk, "ratio": D("10")},  # «коробка» → «блок»
            {"item_unit": dup.units.get().pk, "unit": box.pk, "ratio": D("20")},  # дубль → «коробка»
        ],
        dry_run=False,
    )  # fmt: skip

    assert sorted((u.unit.name, u.ratio) for u in ItemUnit.objects.filter(item=main)) == [
        ("блок", D("10")), ("коробка", D("20")), ("упак.", D("1")),
    ]  # fmt: skip


def test_merge_tablets_into_pack_of_30(db) -> None:
    """Дубль в таблетках (упак. = 30 таб.) объединяется с позицией в упаковках.

    Окно присылает «1 таб. = 1/30 упак.» с округлением до 6 знаков (0,033333), а упаковка дубля
    даёт точное 1/30 — расхождение 1e-5 считалось «количества единиц не сходятся».
    """
    group = ItemGroup.objects.get(name="Препараты")
    upak = Unit.objects.get(name="упак.")
    tab = Unit.objects.get_or_create(name="таб.")[0]
    main = catalog.save_item(
        Item(kind=Kind.GOODS, name="Миртацен уп. 30", group=group, base_unit=upak),
        [
            {"unit": upak, "price": D("660")},
            {"unit": tab, "ratio": D("0.033333"), "price": D("25")},
        ],
    )
    dup = catalog.save_item(
        Item(kind=Kind.GOODS, name="Миртацен 1 табл", group=group, base_unit=tab),
        [{"unit": tab, "price": D("25")}, {"unit": upak, "ratio": D("30"), "for_sale": False}],
    )
    third = D("0.033333")  # как присылает окно: round(1/30, 6)

    summary = catalog.merge_items(
        main.pk, [main.pk, dup.pk], "Миртацен уп. 30", upak.pk,
        [
            {"item_unit": main.units.get(unit=upak).pk, "unit": upak.pk, "ratio": D("1")},
            {"item_unit": main.units.get(unit=tab).pk, "unit": tab.pk, "ratio": third},
            {"item_unit": dup.units.get(unit=tab).pk, "unit": tab.pk, "ratio": third},
            {"item_unit": dup.units.get(unit=upak).pk, "unit": upak.pk, "ratio": D("1")},
        ],
        dry_run=False,
    )  # fmt: skip

    assert [u["unit"] for u in summary["units"]] == ["таб.", "упак."]
    assert not Item.objects.filter(pk=dup.pk).exists()
    assert sorted((u.unit.name, u.ratio, u.price) for u in ItemUnit.objects.filter(item=main)) == [
        ("таб.", D("0.033333"), D("25")),
        ("упак.", D("1"), D("660")),
    ]


def test_merge_still_refuses_real_mismatch(db) -> None:
    """Допуск только на округление: если в карточке дубля «упак. = 4 таб.», а в окне
    таблетка указана как 1/30 упаковки — это ошибка, объединять нельзя."""
    group = ItemGroup.objects.get(name="Препараты")
    upak = Unit.objects.get(name="упак.")
    tab = Unit.objects.get_or_create(name="таб.")[0]
    main = catalog.save_item(
        Item(kind=Kind.GOODS, name="Основная", group=group, base_unit=upak),
        [{"unit": upak, "price": D("660")}],
    )
    dup = catalog.save_item(
        Item(kind=Kind.GOODS, name="Дубль", group=group, base_unit=tab),
        [{"unit": tab, "price": D("25")}, {"unit": upak, "ratio": D("4"), "for_sale": False}],
    )
    with pytest.raises(catalog.CatalogError, match="не сходятся"):
        catalog.merge_items(
            main.pk, [main.pk, dup.pk], "Основная", upak.pk,
            [
                {"item_unit": main.units.get().pk, "unit": upak.pk, "ratio": D("1")},
                {"item_unit": dup.units.get(unit=tab).pk, "unit": tab.pk, "ratio": D("0.033333")},
                {"item_unit": dup.units.get(unit=upak).pk, "unit": upak.pk, "ratio": D("1")},
            ],
        )  # fmt: skip


def test_merged_unit_leads_to_its_keeper(db) -> None:
    """ADR-029: строка открытой страницы со ссылкой на удалённую объединением единицу
    не ломает сохранение — единица ведёт к той, в которую её объединили."""
    group = ItemGroup.objects.get(name="Препараты")
    fl = Unit.objects.get_or_create(name="фл.")[0]
    main = catalog.save_item(Item(kind=Kind.GOODS, name="Мелоксивет фл. 10 мл", group=group, base_unit=fl),
                             [{"unit": fl, "price": D("10")}])  # fmt: skip
    dup = catalog.save_item(Item(kind=Kind.GOODS, name="Мелоксивет 10мл", group=group, base_unit=fl),
                            [{"unit": fl, "price": D("10")}])  # fmt: skip
    old = dup.units.get()

    catalog.merge_items(
        main.pk, [main.pk, dup.pk], main.name, fl.pk,
        [{"item_unit": main.units.get().pk, "unit": fl.pk, "ratio": D("1")},
         {"item_unit": old.pk, "unit": fl.pk, "ratio": D("1")}],
        dry_run=False,
    )  # fmt: skip

    assert catalog.get_item_unit(old.pk) == main.units.get()
