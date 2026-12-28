"""Расход препаратов и расходных материалов по месяцам (PROJECT_PLAN 6.14, блок А).

Таблица «позиция × 12 месяцев» за год: сколько ушло (в единицах учёта), выручка и
себестоимость, итог года, тот же год назад и изменение в %. Пути выбытия:
- sale — продажа по счетам, в том числе перенесённым из VetManager (история до перехода);
- department — расход отделений; write_off — списание; shortage — недостача инвентаризации
  (из журнала склада, появятся с началом складского учёта).

Только чтение: продажи — billing, остальное — inventory.services; позиции — catalog.
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from billing import services
from catalog import services as catalog
from catalog.models import Item
from inventory import services as inventory

ZERO = Decimal("0")
PATHS = {"sale": "продажа по счетам", **inventory.OUTFLOW_KINDS}


def _year(year: int) -> tuple[date, date]:
    return date(year, 1, 1), date(year, 12, 31)


def _collect(year: int, paths: set[str], doctor: str) -> dict[Any, dict[str, Any]]:
    """Сырые суммы по позиции: месяцы (кол-во), пути, выручка, себестоимость, счета."""
    start, end = _year(year)
    acc: dict[Any, dict[str, Any]] = defaultdict(
        lambda: {
            "months": [ZERO] * 12,
            "paths": defaultdict(lambda: ZERO),
            "amount": ZERO,
            "cost": ZERO,
            "invoices": 0,
        }
    )
    if "sale" in paths:
        for r in services.sales_by_item_month(start, end, doctor=doctor):
            row = acc[r["item"]]
            row["months"][r["month"].month - 1] += r["qty"]
            row["paths"]["sale"] += r["qty"]
            row["amount"] += r["amount"]
            row["cost"] += r["cost"]
            row["invoices"] += r["invoices"]
    # Врач есть только у счёта: с фильтром по врачу расход склада не показываем.
    if paths - {"sale"} and not doctor:
        for r in inventory.outflow_by_item_month(start, end):
            if r["kind"] not in paths:
                continue
            row = acc[r["item"]]
            row["months"][r["month"].month - 1] += r["qty"]
            row["paths"][r["kind"]] += r["qty"]
            row["cost"] += r["cost"]
    return acc


def report(year: int, filters: dict[str, Any]) -> dict[str, Any]:
    """filters: path (sale / department / write_off / shortage, пусто — все), group, substance,
    drug_group — id; doctor — id врача счёта; search — часть названия."""
    path = filters.get("path") or ""
    paths = {path} if path in PATHS else set(PATHS)
    doctor = str(filters.get("doctor") or "")
    current = _collect(year, paths, doctor)
    previous = _collect(year - 1, paths, doctor)

    items = Item.all_objects.filter(pk__in=set(current) | set(previous)).select_related(
        "group", "base_unit"
    )
    if filters.get("group"):
        items = items.filter(group_id=filters["group"])
    if filters.get("substance"):
        items = items.filter(substances__id=filters["substance"])
    if filters.get("drug_group"):
        items = items.filter(drug_groups__id=filters["drug_group"])
    for word in str(filters.get("search") or "").split():
        items = items.filter(name__icontains=word)
    item_list = list(items.distinct())

    units: dict[Any, list[dict[str, str]]] = defaultdict(list)
    for u in catalog.item_units_of([i.pk for i in item_list]):
        units[u.item_id].append(
            {"unit_name": u.unit.name, "ratio": format(u.ratio.normalize(), "f")}
        )
    qty_text = catalog.qty_formatter({i.pk for i in item_list})

    rows: list[dict[str, Any]] = []
    month_amount = [ZERO] * 12
    for item in item_list:
        cur = current.get(item.pk)
        prev = previous.get(item.pk)
        total = sum(cur["months"], ZERO) if cur else ZERO
        prev_total = sum(prev["months"], ZERO) if prev else ZERO
        if not total and not prev_total:
            continue
        change = None
        if prev_total:
            change = round((total - prev_total) / prev_total * 100)
        rows.append(
            {
                "item": str(item.pk),
                "name": item.name,
                "active": item.is_active,
                "group": item.group.name if item.group_id else "",
                "base_unit": item.base_unit.name,
                "units": units.get(item.pk, []),
                "months": [
                    format(m.normalize(), "f") for m in (cur["months"] if cur else [ZERO] * 12)
                ],
                "total": total,
                "total_text": qty_text(item.pk, total) if total else "",
                "prev_total": prev_total,
                "prev_text": qty_text(item.pk, prev_total) if prev_total else "",
                "change": change,
                "paths": {k: v for k, v in (cur["paths"].items() if cur else []) if v},
                "amount": cur["amount"] if cur else ZERO,
                "cost": cur["cost"] if cur else ZERO,
                "invoices": cur["invoices"] if cur else 0,
            }
        )
    # Помесячная выручка по выбранным позициям — для графика над таблицей.
    start, end = _year(year)
    if "sale" in paths:
        shown = {r["item"] for r in rows}
        for r in services.sales_by_item_month(start, end, doctor=doctor):
            if str(r["item"]) in shown:
                month_amount[r["month"].month - 1] += r["amount"]
    rows.sort(key=lambda r: (-r["amount"], -r["total"], r["name"]))
    return {
        "year": year,
        "paths": [{"value": k, "label": v} for k, v in PATHS.items()],
        "rows": rows,
        "month_amount": month_amount,
        "totals": {
            "positions": len(rows),
            "amount": sum((r["amount"] for r in rows), ZERO),
            "cost": sum((r["cost"] for r in rows), ZERO),
            "prev_positions": sum(1 for r in rows if r["prev_total"]),
        },
    }


def filters_from(params: Any) -> dict[str, Any]:
    return {
        k: params.get(k) or ""
        for k in ("path", "group", "substance", "drug_group", "doctor", "search")
    }
