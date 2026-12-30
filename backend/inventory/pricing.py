"""Пересмотр цен продажи после приходов (ADR-030).

Закупочная цена — в приходе, цена продажи — в карточке; сама она не меняется. Этот файл
отвечает на три вопроса: у каких товаров закупка изменилась с прошлого пересмотра, какая цена
получается по правилам клиники и не пора ли об этом напомнить. Цену ставит человек.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from typing import Any, TypedDict

from django.db import transaction
from django.db.models import Count, QuerySet, Sum
from django.utils import timezone

from catalog import services as catalog
from catalog.models import Item, ItemUnit, Kind
from inventory.models import PricingSettings, StockDocument, StockLine, StockMovement

D = Decimal
ZERO, ONE, HUNDRED = D("0"), D("1"), D("100")
CENT = D("0.01")


class PricingError(Exception):
    """Ошибка в правилах или ценах. Текст — для пользователя."""


# --- Правила -----------------------------------------------------------------------


def get_settings() -> PricingSettings:
    rules = PricingSettings.objects.order_by("created_at").first()
    return rules or PricingSettings.objects.create()


def _number(value: Any, label: str) -> Decimal:
    try:
        number = D(str(value).replace(",", ".").replace(" ", ""))
    except InvalidOperation as error:
        raise PricingError(f"{label}: введите число.") from error
    if not number.is_finite() or number < 0:
        raise PricingError(f"{label}: число не может быть отрицательным.")
    return number


def _clean_tiers(rows: Any) -> list[dict[str, str | None]]:
    """Ступени по возрастанию, последняя — без верхней границы: цена найдётся для любой закупки."""
    if not isinstance(rows, list) or not rows:
        raise PricingError("Добавьте хотя бы одну ступень наценки.")
    limits: list[tuple[Decimal, Decimal]] = []
    last: Decimal | None = None
    for row in rows:
        percent = _number(row.get("percent"), "Наценка, %")
        if row.get("up_to") in (None, ""):
            if last is not None:
                raise PricingError("Ступень «и выше» может быть только одна.")
            last = percent
            continue
        limit = _number(row["up_to"], "Цена упаковки до")
        if limit == 0:
            raise PricingError("Цена упаковки в ступени должна быть больше 0.")
        limits.append((limit, percent))
    if last is None:
        raise PricingError("Нужна последняя ступень «и выше» — для самых дорогих упаковок.")
    limits.sort()
    if len({limit for limit, _ in limits}) != len(limits):
        raise PricingError("Две ступени с одинаковой границей — оставьте одну.")
    result: list[dict[str, str | None]] = [
        {"up_to": str(limit), "percent": str(percent)} for limit, percent in limits
    ]
    return [*result, {"up_to": None, "percent": str(last)}]


def _clean_min_prices(rows: Any) -> list[dict[str, str]]:
    result: dict[str, str] = {}
    for row in rows or []:
        name = str(row.get("unit") or "").strip()
        if not name:
            raise PricingError("Минимальная цена: выберите единицу.")
        if name in result:
            raise PricingError(f"Минимальная цена для «{name}» указана дважды.")
        result[name] = str(_number(row.get("price"), f"Минимальная цена, {name}"))
    return [{"unit": name, "price": price} for name, price in result.items()]


def save_settings(data: dict[str, Any]) -> PricingSettings:
    rules = get_settings()
    if "tiers" in data:
        rules.tiers = _clean_tiers(data["tiers"])
    if "min_prices" in data:
        rules.min_prices = _clean_min_prices(data["min_prices"])
    for field, label, top in (
        ("part_percent", "Надбавка при продаже частью, %", D("999")),
        ("threshold_percent", "Порог изменения закупки, %", D("999")),
        ("rounding", "Округление", D("10000")),
    ):
        if field in data:
            value = _number(data[field], label)
            if value > top:
                raise PricingError(f"{label}: не больше {top}.")
            setattr(rules, field, value)
    if rules.rounding <= 0:
        raise PricingError("Округление должно быть больше 0.")
    if "remind_days" in data:
        days = _number(data["remind_days"], "Напоминать раз в N дней")
        if days != days.to_integral_value() or days > 365:
            raise PricingError("Напоминать раз в N дней: целое число от 0 до 365.")
        rules.remind_days = int(days)
    rules.save()
    return rules


# --- Расчёт цены --------------------------------------------------------------------


def markup_for(pack_cost: Decimal, rules: PricingSettings) -> Decimal:
    """Наценка по закупочной цене упаковки: «до 200» — меньше 200, «от 200» — 200 и больше."""
    for tier in rules.tiers:
        if tier["up_to"] is None or pack_cost < D(tier["up_to"]):
            return D(tier["percent"])
    return ZERO


def round_up(value: Decimal, step: Decimal) -> Decimal:
    """Округлить вверх до шага клиники (10 сом). У мелких цен такой шаг слишком велик:
    меньше пяти шагов — до 1, меньше 1 (цена за мг) — до 0,01."""
    if value < ONE:
        step = CENT
    elif value < step * 5:
        step = min(step, ONE)
    return ((value / step).quantize(ONE, rounding=ROUND_CEILING) * step).quantize(CENT)


def pack_unit(units: Iterable[ItemUnit]) -> ItemUnit:
    """«Упаковка» для правила — самая крупная единица карточки: упак., а если её нет — флакон."""
    return max(units, key=lambda u: u.ratio)


def suggest_price(
    cost_per_base: Decimal, unit: ItemUnit, pack: ItemUnit, rules: PricingSettings
) -> Decimal:
    """Цена единицы: её доля от закупки упаковки + наценка упаковки (+ надбавка за часть)."""
    price = cost_per_base * unit.ratio
    price *= 1 + markup_for(cost_per_base * pack.ratio, rules) / HUNDRED
    if unit.pk == pack.pk:
        return max(round_up(price, rules.rounding), _lowest(unit, rules))
    return _part_price(price, unit, rules)


def _lowest(unit: ItemUnit, rules: PricingSettings) -> Decimal:
    return next((D(m["price"]) for m in rules.min_prices if m["unit"] == unit.unit.name), ZERO)


def _part_price(share: Decimal, unit: ItemUnit, rules: PricingSettings) -> Decimal:
    """Цена части упаковки: доля + надбавка за продажу частью, вверх до шага, не ниже минимума."""
    price = share * (1 + rules.part_percent / HUNDRED)
    return max(round_up(price, rules.rounding), _lowest(unit, rules))


# --- Что пересмотреть ---------------------------------------------------------------

# Чем продают поштучно. Новому товару без цен предлагается цена упаковки и штуки; мл, мг и г —
# только если цену впишет человек.
PIECES = {"амп.", "фл.", "таб.", "капс.", "шт.", "туба", "банка", "пипетка", "пак.", "доза"}


class UnitRow(TypedDict):
    id: str
    unit: str
    ratio: Decimal
    price: Decimal | None  # сейчас; 0 — всё равно что нет цены
    cost: Decimal | None  # закупка за эту единицу
    suggested: Decimal | None
    active: bool  # продаётся сейчас (а у товара совсем без цен — предлагаем продавать)
    below_cost: bool


class PurchaseRow(TypedDict):
    document: str
    date: Any
    supplier: str
    draft: bool
    pack_cost: Decimal


class PriceRow(TypedDict):
    item: str
    name: str
    group: str
    line: str | None  # строка прихода, от которой считаем
    purchase: PurchaseRow | None
    other_purchases: list[PurchaseRow]  # другие закупки, которые ещё есть на складе
    pack: str
    pack_cost: Decimal | None
    reviewed_cost: Decimal | None  # от какой закупки считали в прошлый раз
    change_percent: Decimal | None
    markup: Decimal | None
    cost_changed: bool  # новая или изменившаяся закупка
    no_price: bool
    needs_review: bool
    units: list[UnitRow]


@dataclass
class _Purchase:
    line: StockLine  # от неё считаем цену
    others: list[StockLine]
    reviewed: Decimal | None  # прошлый пересмотр: закупка за единицу учёта


def _cost(line: StockLine) -> Decimal:
    """Закупка за единицу учёта — из строки прихода, без округления до копеек (мг, мл)."""
    return D(line.price or ZERO) / D(line.item_unit.ratio)


def _receipt_lines() -> QuerySet[StockLine]:
    return StockLine.objects.filter(
        document__kind=StockDocument.Kind.RECEIPT, document__is_deleted=False, price__gt=0
    ).select_related("document__counterparty", "item_unit")


def _purchases() -> dict[Any, _Purchase]:
    """Закупка каждого товара, от которой считать цену.

    Один товар возят разные поставщики по разной цене, а цена продажи одна. Считаем от самой
    дорогой закупки из тех, что ещё есть на складе (и из невыполненных приходов), чтобы ни одна
    упаковка не ушла в убыток. Последняя поставка учитывается всегда: следующая будет похожей.
    """
    in_stock = set(
        StockMovement.objects.exclude(batch=None)
        .values("batch")
        .annotate(qty=Sum("qty_base"))
        .filter(qty__gt=0)
        .values_list("batch", flat=True)
    )
    by_item: dict[Any, list[StockLine]] = {}
    for line in sorted(_receipt_lines(), key=lambda x: (x.document.date, _cost(x)), reverse=True):
        by_item.setdefault(line.item_id, []).append(line)
    result: dict[Any, _Purchase] = {}
    for item, lines in by_item.items():
        draft = StockDocument.Status.DRAFT
        actual = [
            line
            for index, line in enumerate(lines)
            if index == 0 or line.document.status == draft or line.batch_id in in_stock
        ]
        main = max(actual, key=_cost)
        others: dict[Decimal, StockLine] = {}
        for line in actual:
            if _cost(line) != _cost(main):
                others.setdefault(_cost(line), line)
        reviewed = next((x for x in lines if x.reviewed_price is not None), None)
        result[item] = _Purchase(
            main,
            list(others.values()),
            D(reviewed.reviewed_price or ZERO) / D(reviewed.item_unit.ratio) if reviewed else None,
        )
    return result


def _changed(purchase: _Purchase, rules: PricingSettings) -> bool:
    """Пора пересмотреть: по товару цену ещё не смотрели или закупка заметно изменилась."""
    if purchase.line.reviewed_price is not None:
        return False
    if not purchase.reviewed:
        return True
    diff = abs(_cost(purchase.line) - purchase.reviewed) / purchase.reviewed * HUNDRED
    return diff >= rules.threshold_percent and diff > 0


def _unit_rows(
    units: list[ItemUnit], cost: Decimal | None, rules: PricingSettings
) -> tuple[ItemUnit, list[UnitRow]]:
    pack = pack_unit(units)
    priced = any(u.price and u.for_sale for u in units)
    return pack, [
        {
            "id": str(u.pk),
            "unit": u.unit.name,
            "ratio": u.ratio,
            "price": u.price or None,
            "cost": (cost * u.ratio).quantize(CENT) if cost else None,
            "suggested": suggest_price(cost, u, pack, rules) if cost else None,
            "active": bool(u.price and u.for_sale)
            if priced
            else u.pk == pack.pk or u.unit.name in PIECES,
            "below_cost": bool(cost and u.price and u.for_sale and u.price < cost * u.ratio),
        }
        for u in sorted(units, key=lambda u: u.ratio, reverse=True)
    ]


def _purchase_row(line: StockLine, pack: ItemUnit) -> PurchaseRow:
    document = line.document
    return {
        "document": document.supplier_number or document.number,
        "date": document.supplier_date or timezone.localdate(document.date),
        "supplier": document.counterparty.name if document.counterparty else "",
        "draft": document.status == StockDocument.Status.DRAFT,
        "pack_cost": (_cost(line) * pack.ratio).quantize(CENT),
    }


def review(document: Any = None) -> list[PriceRow]:
    """Товары прайса: закупка, цена сейчас и по правилам. Сначала — требующие внимания.

    document — только товары этого прихода. Товары с ценой «наценкой от закупки» не
    показываются: их цену система считает сама.
    """
    rules = get_settings()
    purchases = _purchases()
    items = Item.objects.filter(kind=Kind.GOODS, is_active=True)
    if document is not None:
        lines = StockLine.objects.filter(document=document, document__is_deleted=False)
        items = items.filter(pk__in=lines.values("item"))
    by_item: dict[Any, list[ItemUnit]] = {}
    for unit in catalog.item_units_of(items.values_list("pk", flat=True)).select_related(
        "unit", "item__group"
    ):
        by_item.setdefault(unit.item_id, []).append(unit)
    rows: list[PriceRow] = []
    for item_id, units in by_item.items():
        if any(u.pricing == ItemUnit.Pricing.MARKUP for u in units):
            continue
        purchase = purchases.get(item_id)
        item, cost = units[0].item, _cost(purchase.line) if purchase else None
        pack, unit_rows = _unit_rows(units, cost, rules)
        reviewed = purchase.reviewed if purchase else None
        no_price = not any(u.price for u in units)
        cost_changed = purchase is not None and _changed(purchase, rules)
        rows.append(
            {
                "item": str(item_id),
                "name": item.name,
                "group": item.group.name,
                "line": str(purchase.line.pk) if purchase else None,
                "purchase": _purchase_row(purchase.line, pack) if purchase else None,
                "other_purchases": [_purchase_row(x, pack) for x in purchase.others]
                if purchase
                else [],
                "pack": pack.unit.name,
                "pack_cost": (cost * pack.ratio).quantize(CENT) if cost else None,
                "reviewed_cost": (reviewed * pack.ratio).quantize(CENT) if reviewed else None,
                "change_percent": ((cost / reviewed - 1) * HUNDRED).quantize(D("0.1"))
                if reviewed and cost
                else None,
                "markup": markup_for(cost * pack.ratio, rules) if cost else None,
                "cost_changed": cost_changed,
                "no_price": no_price,
                "needs_review": cost_changed or (no_price and str(item_id) not in rules.not_sold),
                "units": unit_rows,
            }
        )
    rows.sort(key=lambda r: (not r["needs_review"], r["name"].lower()))
    return rows


def receipts(limit: int = 200) -> list[dict[str, Any]]:
    """Накладные для выбора: новые сверху."""
    documents = (
        StockDocument.objects.filter(kind=StockDocument.Kind.RECEIPT)
        .select_related("counterparty")
        .annotate(items=Count("lines__item", distinct=True))
        .filter(items__gt=0)
        .order_by("-date")[:limit]
    )
    return [
        {
            "id": str(d.pk),
            "number": d.supplier_number or d.number,
            "date": d.supplier_date or timezone.localdate(d.date),
            "supplier": d.counterparty.name if d.counterparty else "",
            "draft": d.status == StockDocument.Status.DRAFT,
            "items": d.items,
        }
        for d in documents
    ]


def _item_units(item: Any) -> list[ItemUnit]:
    units = list(catalog.item_units_of([item])) if item else []
    if not units:
        raise PricingError("Товар не найден — обновите страницу.")
    return units


def calculate(item: Any, pack_cost: Any) -> dict[str, Any]:
    """Цены товара от другой закупки упаковки — например, обычной, если поставка со скидкой."""
    cost = _number(pack_cost, "Закупка упаковки")
    if cost == 0:
        raise PricingError("Укажите закупочную цену больше 0.")
    rules, units = get_settings(), _item_units(item)
    _, rows = _unit_rows(units, cost / pack_unit(units).ratio, rules)
    return {"markup": markup_for(cost, rules), "units": rows}


def split_price(item: Any, pack_price: Any) -> dict[str, Decimal]:
    """Цена ампулы, флакона, мл от цены продажи упаковки: доля + надбавка за часть, не ниже
    минимальной. {id единицы: цена}."""
    price = _number(pack_price, "Цена упаковки")
    if price == 0:
        raise PricingError("Укажите цену больше 0.")
    rules, units = get_settings(), _item_units(item)
    pack = pack_unit(units)
    return {
        str(u.pk): _part_price(price * u.ratio / pack.ratio, u, rules)
        for u in units
        if u.pk != pack.pk
    }


# --- Решение человека ----------------------------------------------------------------


@transaction.atomic
def apply(rows: list[dict[str, Any]]) -> int:
    """Поставить выбранные цены и отметить товары пересмотренными.

    rows: [{item, line, pack_cost, not_sold, prices: [{item_unit, price, was}]}]. Пустые prices —
    «оставить как есть»; not_sold — товар без цены не продаём, больше не напоминать.
    Возвращает, сколько цен изменилось. Ошибка в одной — не меняется ничего.
    """
    changes: list[catalog.NewPrice] = []
    not_sold: set[str] = set()
    for row in rows:
        all_units = _item_units(row.get("item"))
        units, name = {str(u.pk): u for u in all_units}, all_units[0].item.name
        for price in row.get("prices") or []:
            if str(price.get("item_unit")) not in units:
                raise PricingError(f"«{name}»: единицу убрали из карточки, обновите страницу.")
            was = price.get("was")
            changes.append(
                {
                    "item_unit": price["item_unit"],
                    "price": _number(price.get("price"), f"«{name}», цена").quantize(CENT),
                    "was": None if was in (None, "") else _number(was, "Прежняя цена"),
                }
            )
        if row.get("not_sold"):
            not_sold.add(str(all_units[0].item_id))
        if row.get("line"):
            _mark_reviewed(row, all_units, name)
    if not_sold:
        rules = PricingSettings.objects.select_for_update().get(pk=get_settings().pk)
        rules.not_sold = sorted({*rules.not_sold, *not_sold})
        rules.save(update_fields=["not_sold"])
    return catalog.set_prices(changes) if changes else 0


def _mark_reviewed(row: dict[str, Any], units: list[ItemUnit], name: str) -> None:
    line = _receipt_lines().filter(pk=row["line"], item=row["item"]).first()
    if line is None:
        raise PricingError(f"«{name}»: приход изменился — обновите страницу.")
    pack_cost = _number(row.get("pack_cost"), f"«{name}», закупка")
    if pack_cost == 0:
        raise PricingError(f"«{name}»: закупочная цена должна быть больше 0.")
    per_base = pack_cost / pack_unit(units).ratio
    line.reviewed_price = max((per_base * line.item_unit.ratio).quantize(CENT), CENT)
    line.save(update_fields=["reviewed_price"])


# --- Напоминание ---------------------------------------------------------------------


def alert(user: Any) -> dict[str, Any]:
    """У скольких товаров новая или изменившаяся закупка и показывать ли напоминание сейчас."""
    rules = get_settings()
    count = sum(_changed(purchase, rules) for purchase in _purchases().values())
    until = rules.snoozed.get(str(user.pk))
    quiet = until is not None and datetime.fromisoformat(until) > timezone.now()
    return {"count": count, "show": count > 0 and not quiet, "remind_days": rules.remind_days}


@transaction.atomic
def snooze(user: Any) -> None:
    """«Напомнить позже»: этому сотруднику — через remind_days дней."""
    rules = PricingSettings.objects.select_for_update().get(pk=get_settings().pk)
    until = timezone.now() + timedelta(days=rules.remind_days)
    rules.snoozed = {**rules.snoozed, str(user.pk): until.isoformat()}
    rules.save(update_fields=["snoozed"])
