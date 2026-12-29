"""Журнал действий: кто, когда и что менял — по журналам изменений записей (simple_history).

Только чтение. Журналы ведутся у всех основных записей (BaseModel, LineModel); здесь
они собраны в одну ленту по разделам. Служебные поля (версия, кто и когда правил) не
показываются; правка, в которой поменялись только они, в ленту не попадает.
"""

from datetime import date, datetime, timedelta
from typing import Any

from django.apps import apps
from django.db import models
from django.utils import timezone

# Разделы ленты: что входит в каждый. Записи без журнала просто пропускаются.
SECTIONS: dict[str, tuple[str, list[str]]] = {
    "invoices": ("Счета", ["billing.invoice"]),
    "cash": ("Касса", ["cash.payment", "cash.cashoperation", "cash.cashshift"]),
    "clients": ("Клиенты и питомцы", ["clients.client", "clients.pet", "clients.clientcontract",
                                       "clients.signaturerequest", "clients.openingbalance"]),
    "medical": ("Медкарты", ["medical.visit", "medical.prevention", "medical.prescription",
                             "laboratory.labresult", "inpatient.hospitalization"]),
    "schedule": ("Запись", ["scheduling.appointment"]),
    "catalog": ("Прайс", ["catalog.item", "catalog.itemunit", "catalog.itemunitbarcode"]),
    "inventory": ("Склад", ["inventory.stockdocument", "inventory.stockline",
                            "inventory.minstock"]),
    "staff": ("Сотрудники", ["core.user", "staff.employee", "staff.workinterval"]),
    "settings": ("Настройки", ["core.clinic", "core.printtemplate"]),
}  # fmt: skip
HIDDEN = {"version", "updated_at", "updated_by", "created_at", "created_by", "node_id",
          "password", "last_login", "ui_settings"}  # fmt: skip
TYPES = {"+": "создал", "~": "изменил", "-": "удалил"}
LIMIT = 100


def _link(label: str, obj: Any) -> str:
    """Куда перейти из строки ленты."""
    pk = getattr(obj, "id", None)  # у записи журнала pk — номер записи журнала, id — самой записи
    direct = {
        "billing.invoice": f"/invoices/{pk}",
        "clients.client": f"/clients/{pk}",
        "clients.pet": f"/pets/{pk}",
        "medical.visit": f"/visits/{pk}",
        "inventory.stockdocument": f"/inventory/documents/{pk}",
        "inpatient.hospitalization": f"/inpatient/{pk}",
    }
    if label in direct:
        return direct[label]
    by_field = {
        "clients.clientcontract": ("client_id", "/clients/{}"),
        "clients.signaturerequest": ("client_id", "/clients/{}"),
        "clients.openingbalance": ("client_id", "/clients/{}"),
        "medical.prevention": ("pet_id", "/pets/{}"),
        "medical.prescription": ("visit_id", "/visits/{}"),
        "inventory.stockline": ("document_id", "/inventory/documents/{}"),
        "laboratory.labresult": ("pet_id", "/pets/{}"),
    }
    if label in by_field:
        field, path = by_field[label]
        value = getattr(obj, field, None)
        return path.format(value) if value else ""
    if label.startswith("catalog."):
        return "/catalog"
    if label.startswith("cash."):
        return "/cash"
    return {
        "scheduling.appointment": "/calendar",
        "core.user": "/staff/employees",
        "staff.employee": "/staff/employees",
        "staff.workinterval": "/staff/schedule",
        "core.clinic": "/clinic-settings",
        "core.printtemplate": "/print-templates",
        "inventory.minstock": "/inventory/stock",
    }.get(label, "")


def _show(model: type[models.Model], field_name: str, value: Any) -> str:
    """Значение поля для людей: ссылка — названием записи, длинный текст — началом."""
    if value is None or value == "":
        return "—"
    try:
        field = model._meta.get_field(field_name)
    except Exception:  # noqa: BLE001 — поле удалили из модели, а в журнале осталось
        return str(value)[:200]
    if isinstance(field, models.ForeignKey):
        related = field.related_model
        manager = getattr(related, "all_objects", related._default_manager)  # type: ignore[union-attr]
        found = manager.filter(pk=value).first()
        return str(found) if found is not None else str(value)
    if isinstance(value, bool):
        return "да" if value else "нет"
    choices = getattr(field, "flatchoices", None)
    if choices:
        return str(dict(choices).get(value, value))
    text = str(value)
    return text if len(text) <= 200 else text[:200] + "…"


def _title(record: Any, model: type[models.Model]) -> str:
    try:
        text = str(record.instance)
    except Exception:  # noqa: BLE001 — запись, ссылающаяся на удалённое
        text = ""
    return text or f"{model._meta.verbose_name} {record.id}"


def feed(
    date_from: date | None = None,
    date_to: date | None = None,
    user: str = "",
    section: str = "",
    before: str = "",
    people_only: bool = False,
) -> dict[str, Any]:
    """Лента: новые сверху, по LIMIT строк; before — время последней строки (ISO) для «ещё»."""
    zone = timezone.get_current_timezone()
    labels = (
        SECTIONS[section][1]
        if section in SECTIONS
        else [label for _, group in SECTIONS.values() for label in group]
    )
    candidates: list[tuple[Any, str, type[models.Model]]] = []
    for label in labels:
        try:
            model = apps.get_model(label)
        except LookupError:
            continue
        history = getattr(model, "history", None)
        if history is None:
            continue
        qs = history.model.objects.select_related("history_user")
        if date_from:
            qs = qs.filter(history_date__gte=datetime.combine(date_from, datetime.min.time(), zone))
        if date_to:
            end = datetime.combine(date_to, datetime.min.time(), zone) + timedelta(days=1)
            qs = qs.filter(history_date__lt=end)
        if user:
            qs = qs.filter(history_user_id=user)
        elif people_only:  # без переноса из VetManager и автоматических правок
            qs = qs.filter(history_user__isnull=False)
        if before:
            qs = qs.filter(history_date__lt=datetime.fromisoformat(before))
        candidates += [(r, label, model) for r in qs.order_by("-history_date")[: LIMIT * 2]]
    candidates.sort(key=lambda c: c[0].history_date, reverse=True)

    rows: list[dict[str, Any]] = []
    last = None
    for record, label, model in candidates:
        if len(rows) >= LIMIT:
            break
        last = record.history_date
        changes = []
        if record.history_type == "~":
            previous = record.prev_record
            if previous is None:
                continue
            for change in record.diff_against(previous).changes:
                if change.field in HIDDEN:
                    continue
                try:
                    label_text = str(
                        getattr(model._meta.get_field(change.field), "verbose_name", change.field)
                    )
                except Exception:  # noqa: BLE001
                    label_text = change.field
                changes.append(
                    {
                        "field": label_text,
                        "old": _show(model, change.field, change.old),
                        "new": _show(model, change.field, change.new),
                    }
                )
            if not changes:
                continue  # поменялись только служебные поля
        who = record.history_user
        rows.append(
            {
                "at": timezone.localtime(record.history_date).isoformat(),
                "user": (who.get_full_name() or who.username) if who else "система",
                "action": TYPES.get(record.history_type, record.history_type),
                "type": record.history_type,
                "kind": str(model._meta.verbose_name),
                "title": _title(record, model),
                "link": _link(label, record),
                "changes": changes,
            }
        )
    more = len(candidates) > 0 and (len(rows) >= LIMIT)
    return {"rows": rows, "next_before": last.isoformat() if (more and last) else ""}


def sections() -> list[dict[str, str]]:
    return [{"value": code, "label": title} for code, (title, _) in SECTIONS.items()]
