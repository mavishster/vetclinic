"""Анализ продаж (ADR-027): строки проведённых счетов за период, сгруппированные по одному
или двум признакам, с фильтрами — и сами строки счетов для любой строки итога.

Пример: «сколько Холликалма ушло в счета за ноябрь и в какие счета» — фильтр по позиции,
группировка по позиции (или по месяцу), затем — строки счетов этой строки итога.
Считаются только проведённые счета, в том числе перенесённые из VetManager. Строка-заголовок
комбинации «одной строкой» не считается — считается её состав (как в «Популярном»).
"""

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.db.models import Count, F, QuerySet, Sum, Value
from django.db.models.functions import Coalesce, Concat, TruncDate, TruncMonth, TruncWeek
from django.utils import timezone

from billing.models import InvoiceLine
from catalog import services as catalog
from catalog.models import Kind
from core.models import Document

ZERO = Decimal("0")
LINES_LIMIT = 2000


def _name(prefix: str) -> Any:
    """«Фамилия Имя» сотрудника (без имени — логин, см. _label)."""
    return Concat(F(f"{prefix}__last_name"), Value(" "), F(f"{prefix}__first_name"))


# Признаки группировки: значение (ключ) и подпись строки.
DIMENSIONS: dict[str, dict[str, Any]] = {
    "item": {"title": "Позиция", "key": F("item_id"), "label": F("item__name")},
    "group": {"title": "Группа", "key": F("item__group_id"), "label": F("item__group__name")},
    "kind": {"title": "Вид", "key": F("item__kind"), "label": F("item__kind")},
    "performer": {
        "title": "Исполнитель",
        "key": F("performer_id"),
        "label": _name("performer"),
        "alt": F("performer__username"),
    },
    "doctor": {
        "title": "Врач счёта",
        "key": F("invoice__doctor_id"),
        "label": _name("invoice__doctor"),
        "alt": F("invoice__doctor__username"),
    },
    "client": {
        "title": "Клиент",
        "key": F("invoice__client_id"),
        "label": Concat(
            F("invoice__client__last_name"), Value(" "), F("invoice__client__first_name")
        ),
    },
    "month": {"title": "Месяц", "trunc": TruncMonth},
    "week": {"title": "Неделя", "trunc": TruncWeek},
    "day": {"title": "День", "trunc": TruncDate},
}
KIND_NAMES = dict(Kind.choices)


def _period(date_from: date, date_to: date) -> tuple[Any, Any]:
    from billing.services import _period as period

    return period(date_from, date_to)


def lines(date_from: date, date_to: date, filters: dict[str, Any]) -> QuerySet[InvoiceLine]:
    """Строки проведённых счетов за период с фильтрами:
    items, groups, performers — списки id; kind; doctor, client — id; search — часть названия."""
    start, end = _period(date_from, date_to)
    rows = InvoiceLine.objects.filter(
        invoice__status=Document.Status.EXECUTED, invoice__date__gte=start, invoice__date__lt=end
    ).exclude(item_unit=None)
    if filters.get("items"):
        rows = rows.filter(item_id__in=filters["items"])
    if filters.get("groups"):
        rows = rows.filter(item__group_id__in=filters["groups"])
    if filters.get("performers"):
        rows = rows.filter(performer_id__in=filters["performers"])
    if filters.get("kind"):
        rows = rows.filter(item__kind=filters["kind"])
    if filters.get("doctor"):
        rows = rows.filter(invoice__doctor_id=filters["doctor"])
    if filters.get("client"):
        rows = rows.filter(invoice__client_id=filters["client"])
    for word in str(filters.get("search") or "").split():
        rows = rows.filter(item__name__icontains=word)
    return rows


def _annotate_keys(rows: QuerySet[InvoiceLine], group_by: list[str]) -> QuerySet[InvoiceLine]:
    zone = timezone.get_current_timezone()
    values: dict[str, Any] = {}
    for dim in group_by:
        spec = DIMENSIONS[dim]
        if "trunc" in spec:
            values[f"k_{dim}"] = spec["trunc"]("invoice__date", tzinfo=zone)
        else:
            values[f"k_{dim}"] = spec["key"]
            values[f"l_{dim}"] = spec["label"]
            if "alt" in spec:
                values[f"a_{dim}"] = spec["alt"]
    return rows.annotate(**values)


def _label_fields(group_by: list[str]) -> list[str]:
    fields = []
    for dim in group_by:
        spec = DIMENSIONS[dim]
        if "trunc" not in spec:
            fields.append(f"l_{dim}")
        if "alt" in spec:
            fields.append(f"a_{dim}")
    return fields


def _label(dim: str, row: dict[str, Any]) -> str:
    key = row[f"k_{dim}"]
    if key is None:
        return "— не указан —"
    if dim == "kind":
        return str(KIND_NAMES.get(key, key))
    if dim == "month":
        return str(key.strftime("%m.%Y"))
    if dim == "week":
        return f"неделя с {key.strftime('%d.%m.%Y')}"
    if dim == "day":
        return str(key.strftime("%d.%m.%Y"))
    return (
        str(row.get(f"l_{dim}") or "").strip() or str(row.get(f"a_{dim}") or "") or "— без имени —"
    )


def summary(
    date_from: date, date_to: date, group_by: list[str], filters: dict[str, Any]
) -> dict[str, Any]:
    """Итоги по группам: количество (если в строке одна позиция), строк, счетов, клиентов,
    сумма до скидки, скидка, выручка, себестоимость. И общий итог."""
    group_by = [d for d in dict.fromkeys(group_by) if d in DIMENSIONS][:2] or ["item"]
    base = lines(date_from, date_to, filters)
    measures = {
        "quantity": Sum("qty_base"),
        "lines": Count("id"),
        "invoices": Count("invoice", distinct=True),
        "clients": Count("invoice__client", distinct=True),
        "discount": Sum("discount"),
        "amount": Sum("amount"),
        "cost": Sum("cost"),
    }
    keyed = _annotate_keys(base, group_by)
    fields = [f"k_{d}" for d in group_by] + _label_fields(group_by)
    # Количество складывается только у одной позиции: таблетки с флаконами не суммируются.
    by_item = "item" in group_by
    if not by_item:
        fields.append("item_id")
    raw = list(keyed.values(*fields).annotate(**measures).order_by())

    groups: dict[tuple[Any, ...], dict[str, Any]] = {}
    for r in raw:
        key = tuple(r[f"k_{d}"] for d in group_by)
        row = groups.get(key)
        if row is None:
            row = groups[key] = {
                "key": {
                    d: (str(r[f"k_{d}"]) if r[f"k_{d}"] is not None else None) for d in group_by
                },
                "labels": {d: _label(d, r) for d in group_by},
                "items": set(),
                "quantity": ZERO,
                "lines": 0,
                "invoices": 0,
                "clients": 0,
                "discount": ZERO,
                "amount": ZERO,
                "cost": ZERO,
            }
        row["items"].add(r["k_item"] if by_item else r["item_id"])
        row["quantity"] += r["quantity"] or ZERO
        row["lines"] += r["lines"]
        row["discount"] += r["discount"] or ZERO
        row["amount"] += r["amount"] or ZERO
        row["cost"] += r["cost"] or ZERO
        row["invoices"] += r["invoices"]  # уточняется ниже, если позиций несколько
        row["clients"] += r["clients"]
    if not by_item:
        # Один счёт с двумя позициями группы — один счёт, а не два.
        exact = keyed.values(*[f"k_{d}" for d in group_by]).annotate(
            invoices=Count("invoice", distinct=True),
            clients=Count("invoice__client", distinct=True),
        )
        for r in exact.order_by():
            row = groups.get(tuple(r[f"k_{d}"] for d in group_by))
            if row is not None:
                row["invoices"], row["clients"] = r["invoices"], r["clients"]

    item_ids = {i for row in groups.values() for i in row["items"] if i is not None}
    qty_text = catalog.qty_formatter(item_ids)
    result = []
    for row in groups.values():
        items = row.pop("items")
        single = next(iter(items)) if len(items) == 1 else None
        row["quantity_text"] = qty_text(single, row["quantity"]) if single else ""
        row["quantity"] = row["quantity"] if single else None
        row["positions"] = len(items)
        result.append(row)
    result.sort(key=lambda r: tuple(_sort_key(d, r) for d in group_by))

    totals = base.aggregate(
        lines=Count("id"),
        invoices=Count("invoice", distinct=True),
        clients=Count("invoice__client", distinct=True),
        positions=Count("item", distinct=True),
        discount=Coalesce(Sum("discount"), ZERO),
        amount=Coalesce(Sum("amount"), ZERO),
        cost=Coalesce(Sum("cost"), ZERO),
    )
    if totals["positions"] == 1:
        only = base.values_list("item_id", flat=True).first()
        quantity = base.aggregate(q=Sum("qty_base"))["q"] or ZERO
        totals["quantity_text"] = catalog.qty_text(only, quantity)
    return {
        "group_by": [{"name": d, "title": DIMENSIONS[d]["title"]} for d in group_by],
        "rows": result,
        "totals": totals,
    }


def _sort_key(dim: str, row: dict[str, Any]) -> Any:
    # Периоды — по времени, остальное — по выручке (больше — выше), затем по названию.
    if "trunc" in DIMENSIONS[dim]:
        return row["key"][dim] or ""
    return (-row["amount"], row["labels"][dim])


def detail(
    date_from: date, date_to: date, filters: dict[str, Any], key: dict[str, str]
) -> dict[str, Any]:
    """Строки счетов одной строки итога (key — значения признаков этой строки): дата, счёт,
    клиент, питомец, позиция, количество, сумма, исполнитель. Не больше LINES_LIMIT строк."""
    dims = [d for d in key if d in DIMENSIONS]
    rows = _annotate_keys(lines(date_from, date_to, filters), dims)
    for dim in dims:
        value = key[dim]
        if "trunc" in DIMENSIONS[dim]:
            # Период строки — по местным датам: месяц, неделя (7 дней) или день.
            first = date.fromisoformat(str(value)[:10])
            last = {
                "month": (first.replace(day=28) + timedelta(days=4)).replace(day=1)
                - timedelta(days=1),
                "week": first + timedelta(days=6),
                "day": first,
            }[dim]
            start, end = _period(first, last)
            rows = rows.filter(invoice__date__gte=start, invoice__date__lt=end)
        elif value in (None, "", "None"):
            rows = rows.filter(**{f"k_{dim}__isnull": True})
        else:
            rows = rows.filter(**{f"k_{dim}": value})
    total = rows.count()
    picked = rows.select_related(
        "invoice__client", "invoice__pet", "item", "item_unit__unit", "performer"
    ).order_by("invoice__date", "invoice__number", "position")[:LINES_LIMIT]
    return {
        "count": total,
        "truncated": total > LINES_LIMIT,
        "lines": [
            {
                "invoice": str(line.invoice_id),
                "number": line.invoice.number,
                "date": timezone.localtime(line.invoice.date).strftime("%d.%m.%Y %H:%M"),
                "client": str(line.invoice.client_id),
                "client_name": line.invoice.client.full_name,
                "pet_name": line.invoice.pet.name if line.invoice.pet else "",
                "item": line.item.name,
                "quantity": line.quantity,
                "unit": line.item_unit.unit.name if line.item_unit else "",
                "price": line.price,
                "discount": line.discount,
                "amount": line.amount,
                "cost": line.cost,
                "performer": _user_name(line.performer),
            }
            for line in picked
        ],
    }


def _user_name(user: Any) -> str:
    if user is None:
        return ""
    return " ".join(p for p in (user.last_name, user.first_name) if p) or user.username


def filters_from(params: Any) -> dict[str, Any]:
    """Фильтры из адреса: ?items=id,id&groups=…&performers=…&kind=&doctor=&client=&search=."""

    def ids(name: str) -> list[str]:
        return [v for v in str(params.get(name) or "").split(",") if v.strip()]

    return {
        "items": ids("items"),
        "groups": ids("groups"),
        "performers": ids("performers"),
        "kind": params.get("kind") or "",
        "doctor": params.get("doctor") or "",
        "client": params.get("client") or "",
        "search": params.get("search") or "",
    }
