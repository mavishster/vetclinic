"""Сохранность введённого в складских документах (ADR-029)."""

from decimal import Decimal as D
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from catalog import services as catalog
from catalog.models import Item, ItemGroup, ItemUnit, Kind, Unit
from core.models import RejectedWrite
from inventory.models import StockLine, Warehouse

URL = "/api/inventory/documents/"


def _client(name: str) -> APIClient:
    client = APIClient()
    client.force_authenticate(
        get_user_model().objects.create_superuser(username=name, password="x", last_name=name)
    )
    return client


@pytest.fixture
def desk(db: Any) -> APIClient:
    return _client("Петрова")


@pytest.fixture
def doctor(db: Any) -> APIClient:
    return _client("Иванов")


def _drug(name: str) -> Item:
    fl = Unit.objects.get_or_create(name="фл.")[0]
    group = ItemGroup.objects.get(name="Препараты")
    return catalog.save_item(
        Item(kind=Kind.GOODS, name=name, group=group, base_unit=fl),
        [{"unit": fl, "price": D("10")}],
    )


def _doc(client: APIClient, kind: str = "inventory") -> dict[str, Any]:
    warehouse = str(Warehouse.objects.get(name="Основной склад").pk)
    return client.post(
        URL, {"kind": kind, "warehouse": warehouse, "lines": []}, format="json"
    ).json()


def _lines(client: APIClient, doc: dict[str, Any], ops: list[Any], tab: str = "t1") -> Any:
    return client.post(f"{URL}{doc['id']}/lines/", {"ops": ops, "tab": tab}, format="json")


def test_case_of_december_15_merge_does_not_block_saving(desk: APIClient) -> None:
    """В открытом черновике строка на дубль; во вкладке прайса дубль объединили.
    Раньше каждое сохранение получало «объект не существует» и введённое терялось."""
    main, dup = _drug("Мелоксивет 0,2% фл. 10 мл"), _drug("Мелоксивет 0,2% 1 мл")
    doc = _doc(desk)
    old_unit = str(dup.units.get().pk)
    added = _lines(desk, doc, [{"op": "add", "key": "k1", "item_unit": old_unit, "quantity": "2"}])
    fl = Unit.objects.get(name="фл.")
    catalog.merge_items(
        main.pk, [main.pk, dup.pk], main.name, fl.pk,
        [{"item_unit": main.units.get().pk, "unit": fl.pk, "ratio": D("1")},
         {"item_unit": dup.units.get().pk, "unit": fl.pk, "ratio": D("1")}],
        dry_run=False,
    )  # fmt: skip

    # Страница не перезагружалась: добавляет ещё строку со старой единицей.
    response = _lines(
        desk, doc, [{"op": "add", "key": "k2", "item_unit": old_unit, "quantity": "3"}]
    )

    assert added.status_code == 200 and response.status_code == 200
    assert response.json()["lines"][0]["item_unit"] == str(main.units.get().pk)
    assert StockLine.objects.filter(document_id=doc["id"]).count() == 2


def test_only_changed_line_travels(desk: APIClient) -> None:
    drug = _drug("Витамины")
    doc = _doc(desk)
    unit = str(drug.units.get().pk)
    _lines(
        desk,
        doc,
        [{"op": "add", "key": f"k{i}", "item_unit": unit, "quantity": i} for i in range(1, 40)],
    )
    line = StockLine.objects.filter(document_id=doc["id"]).first()
    assert line is not None

    response = _lines(desk, doc, [{"op": "update", "id": line.pk, "version": 1, "quantity": "7"}])

    assert [x["quantity"] for x in response.json()["lines"]] == ["7.000"]
    assert StockLine.objects.filter(document_id=doc["id"]).count() == 39


def test_stale_tab_does_not_overwrite_a_line(desk: APIClient) -> None:
    drug = _drug("Витамины")
    doc = _doc(desk, "receipt")
    unit = str(drug.units.get().pk)
    _lines(desk, doc, [{"op": "add", "key": "k", "item_unit": unit, "quantity": 1, "price": "5"}])
    line = StockLine.objects.get(document_id=doc["id"])
    _lines(desk, doc, [{"op": "update", "id": line.pk, "version": 1, "quantity": "4"}])

    stale = _lines(desk, doc, [{"op": "update", "id": line.pk, "version": 1, "quantity": "9"}])

    assert stale.status_code == 409
    assert stale.json()["conflicts"] == [{"id": line.pk, "op": "update", "reason": "changed"}]
    line.refresh_from_db()
    assert line.quantity == 4


def test_inventory_is_entered_by_one_person_at_a_time(desk: APIClient, doctor: APIClient) -> None:
    drug = _drug("Витамины")
    doc = _doc(desk)
    unit = str(drug.units.get().pk)
    _lines(desk, doc, [{"op": "add", "key": "k", "item_unit": unit, "quantity": 1}], tab="desk")

    response = _lines(
        doctor, doc, [{"op": "add", "key": "k", "item_unit": unit, "quantity": 5}], tab="doc"
    )

    assert response.status_code == 423
    assert "Петрова" in response.json()["detail"]
    assert StockLine.objects.filter(document_id=doc["id"]).count() == 1
    assert RejectedWrite.objects.count() == 0  # не потеря: введённое осталось на странице


def test_receipt_is_shared_header_edits_merge(desk: APIClient, doctor: APIClient) -> None:
    """Приход собирают вместе: разные поля шапки объединяются, одно поле — конфликт."""
    doc = _doc(desk, "receipt")
    base = {"base_version": doc["version"]}
    one = desk.patch(f"{URL}{doc['id']}/", {**base, "changes": {"comment": "от Петровой"},
                     "original": {"comment": ""}}, format="json")  # fmt: skip
    two = doctor.patch(f"{URL}{doc['id']}/", {**base, "changes": {"supplier_number": "Н-15"},
                       "original": {"supplier_number": ""}}, format="json")  # fmt: skip
    three = doctor.patch(f"{URL}{doc['id']}/", {**base, "changes": {"comment": "от Иванова"},
                         "original": {"comment": ""}}, format="json")  # fmt: skip

    assert one.status_code == 200 and two.status_code == 200
    assert two.json()["comment"] == "от Петровой" and two.json()["supplier_number"] == "Н-15"
    assert three.status_code == 409
    assert three.json()["conflicts"]["comment"]["theirs"] == "от Петровой"


def test_units_of_all_lines_in_one_answer(desk: APIClient) -> None:
    a, b = _drug("Витамины"), _drug("Капли")
    doc = _doc(desk)
    _lines(desk, doc, [{"op": "add", "key": "1", "item_unit": str(a.units.get().pk), "quantity": 1},
                       {"op": "add", "key": "2", "item_unit": str(b.units.get().pk), "quantity": 1}])  # fmt: skip

    units = desk.get(f"{URL}{doc['id']}/units/").json()

    assert set(units) == {str(a.pk), str(b.pk)}


def test_line_errors_are_readable_and_kept(desk: APIClient) -> None:
    drug = _drug("Витамины")
    doc = _doc(desk)
    response = _lines(
        desk,
        doc,
        [{"op": "add", "key": "k", "item_unit": str(drug.units.get().pk), "quantity": "-1"}],
    )

    assert response.status_code == 400
    assert "не может быть отрицательным" in response.json()["non_field_errors"][0]
    assert RejectedWrite.objects.get().request_body["ops"][0]["quantity"] == "-1"


def _order(doc: dict[str, Any], client: APIClient) -> list[str]:
    """Названия строк в том порядке, в каком их покажет страница после перезагрузки."""
    return [line["item_name"] for line in client.get(f"{URL}{doc['id']}/").json()["lines"]]


def test_last_added_line_stays_on_top_after_reload(desk: APIClient) -> None:
    """Добавленное последним — первой строкой и после перезагрузки (18.12: Мелоксивет
    «уехал» вниз списка из 242 строк)."""
    a, b, c = _drug("Анальгин"), _drug("Бутомидор"), _drug("Цефтриаксон")
    doc = _doc(desk)
    unit = lambda item: str(item.units.get().pk)  # noqa: E731
    _lines(desk, doc, [{"op": "add", "key": "k1", "item_unit": unit(a), "quantity": "1"}])
    # Два новых за одно сохранение: страница шлёт снизу вверх, верхняя — последней.
    _lines(desk, doc, [
        {"op": "add", "key": "k2", "item_unit": unit(b), "quantity": "1"},
        {"op": "add", "key": "k3", "item_unit": unit(c), "quantity": "1"},
    ])  # fmt: skip
    assert _order(doc, desk) == ["Цефтриаксон", "Бутомидор", "Анальгин"]

    # Отсканировали Анальгин ещё раз — строка поднялась наверх и там остаётся.
    line = StockLine.objects.get(document_id=doc["id"], item=a)
    response = _lines(
        desk, doc, [{"op": "update", "id": line.pk, "version": 1, "quantity": "2", "top": True}]
    )
    assert response.status_code == 200
    assert _order(doc, desk) == ["Анальгин", "Цефтриаксон", "Бутомидор"]


def test_whole_list_keeps_its_order(desk: APIClient) -> None:
    """Строки целиком (создание, «заполнить остатками»): первая в списке — сверху."""
    a, b = _drug("Анальгин"), _drug("Бутомидор")
    warehouse = str(Warehouse.objects.get(name="Основной склад").pk)
    doc = desk.post(URL, {"kind": "inventory", "warehouse": warehouse, "lines": [
        {"item_unit": str(a.units.get().pk), "quantity": "1"},
        {"item_unit": str(b.units.get().pk), "quantity": "1"},
    ]}, format="json").json()  # fmt: skip
    assert _order(doc, desk) == ["Анальгин", "Бутомидор"]


def test_migration_puts_newest_lines_on_top(desk: APIClient) -> None:
    """Перенумерация 0016: старые строки — как стояли (номер 0 был сверху), добавленные
    по одной после 17.12 (были внизу) — наверх, самая поздняя первой."""
    import importlib

    from django.apps import apps

    migration = importlib.import_module("inventory.migrations.0016_lines_newest_first")
    a, b, c, d = (_drug(n) for n in ("Анальгин", "Бутомидор", "Цефтриаксон", "Догферон"))
    doc = _doc(desk)
    unit = lambda item: str(item.units.get().pk)  # noqa: E731
    for i, item in enumerate((a, b, c, d)):
        _lines(desk, doc, [{"op": "add", "key": f"k{i}", "item_unit": unit(item), "quantity": "1"}])
    lines = {line.item_id: line for line in StockLine.objects.filter(document_id=doc["id"])}
    # До 17.12: Анальгин и Бутомидор записаны целиком (Бутомидор был сверху, номер 0), без журнала.
    StockLine.history.filter(id__in=[lines[a.pk].pk, lines[b.pk].pk]).delete()
    for item, position in ((b, 0), (a, 1), (c, 2), (d, 3)):  # старый порядок «меньше — выше»
        StockLine.objects.filter(pk=lines[item.pk].pk).update(position=position)

    migration.newest_first(apps, None)

    assert _order(doc, desk) == ["Догферон", "Цефтриаксон", "Бутомидор", "Анальгин"]


def test_unit_used_in_draft_cannot_be_removed_from_card(desk: APIClient) -> None:
    """21.12: из карточки убрали «упак.», выбранную в строке инвентаризации, — после этого
    не сохранялась вся инвентаризация. Теперь убрать такую единицу нельзя, и сказано где."""
    fl = Unit.objects.get_or_create(name="фл.")[0]
    pack = Unit.objects.get_or_create(name="упак.")[0]
    group = ItemGroup.objects.get(name="Препараты")
    item = catalog.save_item(
        Item(kind=Kind.GOODS, name="Миртацен", group=group, base_unit=fl),
        [{"unit": fl, "price": D("10")}, {"unit": pack, "ratio": D("10"), "price": D("90")}],
    )
    pack_unit = item.units.get(unit=pack)
    doc = _doc(desk)
    _lines(desk, doc, [{"op": "add", "key": "k1", "item_unit": str(pack_unit.pk), "quantity": "2"}])

    with pytest.raises(catalog.CatalogError, match="«упак.» нельзя убрать.*K1-.*Миртацен"):
        catalog.save_item(item, [{"id": item.units.get(unit=fl).pk, "unit": fl, "price": D("10")}])
    assert item.units.filter(unit=pack).exists()


def test_line_with_removed_unit_names_the_item(desk: APIClient) -> None:
    """Если единицу всё же убрали (до исправления), ошибка называет товар и что сделать."""
    item = _drug("Миртацен")
    unit = item.units.get()
    doc = _doc(desk)
    ItemUnit.objects.filter(pk=unit.pk).update(is_deleted=True)
    response = _lines(
        desk, doc, [{"op": "add", "key": "k1", "item_unit": str(unit.pk), "quantity": "2"}]
    )
    assert response.status_code == 400
    assert "«Миртацен»: единицу «фл.» убрали из карточки" in str(response.json())
