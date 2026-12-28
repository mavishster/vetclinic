"""API счетов: счёт со строками, выполнение и откат, подбор позиций, печать, отчёт."""

from datetime import date
from decimal import Decimal
from typing import Any

from django.db.models import F, Q, QuerySet
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from billing import analysis, consumption, services
from billing.models import Invoice, InvoiceLine
from clients import services as clients
from core import services as core
from core.api import reports
from core.api.permissions import ModelPermissions, can_view_cost, require_special, requires
from core.excel import xlsx_response
from core.models import DocumentError, PrintTemplate
from staff import services as staff


class LineSerializer(serializers.ModelSerializer):  # type: ignore[type-arg]
    def to_representation(self, line: Any) -> dict[str, Any]:
        data = super().to_representation(line)
        if not can_view_cost(self.context.get("request")):
            data.pop("cost", None)  # себестоимость — только с особым правом
            data.pop("unit_cost", None)
            data.pop("cost_source", None)
        return data

    name = serializers.CharField(source="item.name", read_only=True)
    max_discount = serializers.SerializerMethodField()
    unit_cost = serializers.SerializerMethodField()
    cost_source = serializers.SerializerMethodField()
    kind = serializers.CharField(source="item.kind", read_only=True)
    unit_name = serializers.SerializerMethodField()
    performer_name = serializers.CharField(
        source="performer.short_name", read_only=True, default=""
    )
    price_min = serializers.SerializerMethodField()
    price_max = serializers.SerializerMethodField()

    class Meta:
        model = InvoiceLine
        fields = [
            "id",
            "item",
            "item_unit",
            "parent",
            "name",
            "kind",
            "unit_name",
            "quantity",
            "list_price",
            "price",
            "manual_price",
            "price_min",
            "price_max",
            "discount_percent",
            "max_discount",
            "unit_cost",
            "cost_source",
            "discount",
            "amount",
            "performer",
            "performer_name",
            "cost",
        ]

    def _limit(self, line: InvoiceLine) -> Any:
        if line.item_unit is None:
            return None
        return services.discount_limit(line.item_unit, line.price, line.invoice.warehouse_id)

    def get_max_discount(self, line: InvoiceLine) -> dict[str, str] | None:
        """Предельная скидка строки и почему (лимит клиники или себестоимость)."""
        limit = self._limit(line)
        return (
            None if limit is None else {"percent": str(limit["percent"]), "reason": limit["reason"]}
        )

    def get_unit_cost(self, line: InvoiceLine) -> str | None:
        """Ожидаемая себестоимость единицы — для оператора с правом «Видеть себестоимость»."""
        limit = self._limit(line)
        return None if limit is None or limit["cost"] is None else str(limit["cost"])

    def get_cost_source(self, line: InvoiceLine) -> str:
        limit = self._limit(line)
        return "" if limit is None else limit["cost_source"]

    def get_unit_name(self, line: InvoiceLine) -> str:
        return line.item_unit.unit.name if line.item_unit else "компл."

    def get_price_min(self, line: InvoiceLine) -> str | None:
        value = line.item_unit.price_min if line.item_unit else None
        return None if value is None else str(value)

    def get_price_max(self, line: InvoiceLine) -> str | None:
        value = line.item_unit.price_max if line.item_unit else None
        return None if value is None else str(value)


class InvoiceSerializer(serializers.ModelSerializer):  # type: ignore[type-arg]
    unpaid = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    payment_status = serializers.CharField(read_only=True)
    client_credit = serializers.SerializerMethodField()
    lines = LineSerializer(many=True, read_only=True)
    input_lines = serializers.ListField(
        child=serializers.DictField(), write_only=True, required=False
    )
    client_name = serializers.CharField(source="client.full_name", read_only=True)
    pet_name = serializers.CharField(source="pet.name", read_only=True, default="")
    doctor_name = serializers.CharField(source="doctor.short_name", read_only=True, default="")
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    client_balance = serializers.SerializerMethodField()
    client_discount = serializers.DecimalField(
        source="client.discount_percent", read_only=True, max_digits=5, decimal_places=2
    )
    margin = serializers.SerializerMethodField()

    def get_margin(self, invoice: Invoice) -> dict[str, Any] | None:
        """Прибыль счёта — только с правом «Видеть себестоимость»."""
        if not can_view_cost(self.context.get("request")) or invoice.pk is None:
            return None
        return services.margin_text(services.invoice_margin(invoice))

    class Meta:
        model = Invoice
        fields = [
            "id",
            "number",
            "date",
            "status",
            "status_label",
            "client",
            "client_name",
            "client_balance",
            "client_discount",
            "pet",
            "pet_name",
            "doctor",
            "doctor_name",
            "appointment",
            "visit",
            "warehouse",
            "discount_percent",
            "discount_amount",
            "subtotal",
            "discount_total",
            "total",
            "margin",
            "paid_amount",
            "is_quick",
            "unpaid",
            "payment_status",
            "client_credit",
            "comment",
            "lines",
            "input_lines",
            "executed_at",
            "created_at",
        ]
        read_only_fields = [
            "number",
            "status",
            "subtotal",
            "discount_total",
            "total",
            "paid_amount",
            "executed_at",
        ]

    def get_client_credit(self, invoice: Invoice) -> str:
        """Нераспределённые деньги клиента (аванс) — пойдут в оплату."""
        return str(services.client_credit(invoice.client_id))

    def get_client_balance(self, invoice: Invoice) -> str:
        return str(clients.balance(invoice.client_id))

    def _save(self, invoice: Invoice, data: dict[str, Any]) -> Invoice:
        lines = data.pop("input_lines", None)
        for field, value in data.items():
            setattr(invoice, field, value)
        try:
            return services.save_invoice(invoice, lines)  # type: ignore[arg-type]
        except (services.InvoiceError, DocumentError) as error:
            raise ValidationError({"non_field_errors": [str(error)]}) from error

    def create(self, validated_data: dict[str, Any]) -> Invoice:
        return self._save(Invoice(), validated_data)

    def update(self, instance: Invoice, validated_data: dict[str, Any]) -> Invoice:
        return self._save(instance, validated_data)


class InvoicePagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"


class InvoiceViewSet(viewsets.ModelViewSet):  # type: ignore[type-arg]
    """Счета. Фильтры: ?status=, ?client=, ?pet=, ?search= (номер, клиент), ?from=&to=."""

    serializer_class = InvoiceSerializer
    pagination_class = InvoicePagination
    queryset = Invoice.objects.all()

    def get_queryset(self) -> QuerySet[Invoice]:
        queryset = Invoice.objects.select_related("client", "pet", "doctor").prefetch_related(
            "lines__item", "lines__item_unit__unit", "lines__performer"
        )
        params = self.request.query_params
        for field in ("status", "client", "pet"):
            if value := params.get(field):
                queryset = queryset.filter(**{field: value})
        if search := params.get("search", "").strip():
            queryset = queryset.filter(
                Q(number__icontains=search) | Q(client__last_name__icontains=search)
            )
        if params.get("unpaid", "").lower() in {"1", "true"}:
            queryset = queryset.filter(status=Invoice.Status.EXECUTED, paid_amount__lt=F("total"))
        if params.get("from"):
            queryset = queryset.filter(date__date__gte=params["from"])
        if params.get("to"):
            queryset = queryset.filter(date__date__lte=params["to"])
        return queryset

    def _run(self, operation: Any) -> Response:
        invoice = self.get_object()
        try:
            operation(invoice)
        except (services.InvoiceError, DocumentError) as error:
            raise ValidationError({"non_field_errors": [str(error)]}) from error
        return Response(self.get_serializer(self.get_object()).data)

    def destroy(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        invoice = self.get_object()
        try:
            invoice.delete()  # выполненный удалить нельзя — сначала откат
        except DocumentError as error:
            raise ValidationError({"non_field_errors": [str(error)]}) from error
        return Response(status=204)

    @action(detail=True, methods=["post"])
    def execute(self, request: Request, pk: str | None = None) -> Response:
        return self._run(core.execute_document)

    @action(detail=True, methods=["post"])
    def rollback(self, request: Request, pk: str | None = None) -> Response:
        require_special(request, "billing.rollback_invoice")
        return self._run(core.rollback_document)

    @action(detail=False, methods=["get"])
    def guest(self, request: Request) -> Response:
        """Служебный клиент «Гость» для быстрого счёта."""
        guest = clients.guest_client()
        return Response({"id": str(guest.pk), "name": guest.full_name})

    @action(detail=False, methods=["get"])
    def credit(self, request: Request) -> Response:
        """Деньги клиента: ?client= → баланс (+ аванс / − долг) и нераспределённое (аванс)."""
        client = request.query_params.get("client")
        if not client:
            raise ValidationError({"client": ["Укажите клиента."]})
        return Response(
            {"balance": str(clients.balance(client)), "credit": str(services.client_credit(client))}
        )

    @action(detail=True, methods=["patch"])
    def details(self, request: Request, pk: str | None = None) -> Response:
        """Выполненный счёт: поправить врача, питомца, исполнителей строк — без отката.
        {"doctor": id|null, "pet": id|null, "performers": {"<id строки>": id|null}}"""
        invoice = self.get_object()
        kwargs: dict[str, Any] = {}
        for field in ("doctor", "pet"):
            if field in request.data:
                kwargs[field] = request.data.get(field) or None
        try:
            services.update_details(
                invoice, performers=request.data.get("performers") or {}, **kwargs
            )
        except (services.InvoiceError, DocumentError) as error:
            raise ValidationError({"non_field_errors": [str(error)]}) from error
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=False, methods=["post"], url_path="from-visit")
    def from_visit(self, request: Request) -> Response:
        """Счёт по записи медкарты: черновик с отмеченными через «@» позициями."""
        from medical import services as medical

        visit = medical.get_visit(request.data.get("visit"))
        if visit is None:
            raise NotFound("Запись медкарты не найдена.")
        try:
            invoice = services.invoice_for_visit(visit)
        except services.InvoiceError as error:
            raise ValidationError({"non_field_errors": [str(error)]}) from error
        return Response(self.get_serializer(invoice).data)

    @action(detail=False, methods=["get"])
    def lookup(self, request: Request) -> Response:
        """Позиции для счёта: ?search= или ?barcode=, ?warehouse=."""
        params = request.query_params
        found = services.lookup(
            params.get("search", ""), params.get("barcode", ""), params.get("warehouse") or None
        )
        if not can_view_cost(request):
            for row in found:
                row.pop("unit_cost", None)  # себестоимость — только с особым правом
                row.pop("cost_source", None)
        return Response(found)

    @action(detail=False, methods=["get"])
    def performers(self, request: Request) -> Response:
        """Кого можно указать исполнителем: работающие сотрудники."""
        return Response(
            [{"id": str(u.pk), "name": u.short_name or u.username} for u in staff.active_users()]
        )

    @action(detail=True, methods=["get"])
    def print(self, request: Request, pk: str | None = None) -> HttpResponse:
        invoice = self.get_object()
        templates = PrintTemplate.objects.filter(kind="invoice", is_active=True)
        template_id = request.query_params.get("template")
        template = (
            templates.filter(pk=template_id).first()
            if template_id
            else templates.order_by("name").first()
        )
        if template is None:
            raise ValidationError({"template": ["Нет печатной формы «Счёт»."]})
        return HttpResponse(
            core.render_print(template, services.print_context(invoice)),
            content_type="application/pdf",
        )


class PerformersReport(APIView):
    """Выручка по исполнителям: ?from=&to= (по умолчанию — текущий месяц)."""

    queryset = Invoice.objects.none()
    # Право раздела «Выручка» — вместо просмотра счетов: руководитель может открыть
    # выручку тому, кому счета не нужны, и наоборот.
    permission_classes = [requires("core.view_revenueaccess")]

    def get_queryset(self) -> QuerySet[Invoice]:
        return Invoice.objects.none()

    def get(self, request: Request) -> Response:
        today = timezone.localdate()
        try:
            date_from = date.fromisoformat(
                request.query_params.get("from") or today.replace(day=1).isoformat()
            )
            date_to = date.fromisoformat(request.query_params.get("to") or today.isoformat())
        except ValueError as error:
            raise ValidationError({"from": ["Даты в формате ГГГГ-ММ-ДД."]}) from error
        rows = services.revenue_by_performer(date_from, date_to)
        show_cost = can_view_cost(request)
        return Response(
            [
                {**r, "amount": str(r["amount"]), "cost": str(r["cost"]) if show_cost else None}
                for r in rows
            ]
        )


# --- Отчёты ------------------------------------------------------------------------


class _InvoiceReport(APIView):
    queryset = Invoice.objects.none()  # права — просмотр счетов и раздел «Отчёты»
    permission_classes = [ModelPermissions, requires("core.view_reportsaccess")]

    def get_queryset(self) -> QuerySet[Invoice]:
        return Invoice.objects.none()


class SalesReportView(_InvoiceReport):
    """Продажи по дням: ?from=&to= (&export=xlsx)."""

    def get(self, request: Request) -> HttpResponse:
        date_from, date_to = reports.period(request)
        rows = services.sales_by_day(date_from, date_to)
        hide = set() if can_view_cost(request) else {"cost"}
        if reports.wants_excel(request):
            columns = [
                ("day", "День", 12),
                ("invoices", "Счетов", 10),
                ("subtotal", "Сумма", 14),
                ("discount", "Скидка", 12),
                ("total", "К оплате", 14),
            ]
            if not hide:
                columns.append(("cost", "Себестоимость", 14))
            return xlsx_response("sales.xlsx", "Продажи", columns, rows)
        return Response(reports.as_text(rows, hide))


class TopItemsReportView(_InvoiceReport):
    """Популярные услуги и товары: ?from=&to=&kind=service|goods (&export=xlsx)."""

    def get(self, request: Request) -> HttpResponse:
        date_from, date_to = reports.period(request)
        rows = services.top_items(date_from, date_to, request.query_params.get("kind") or None)
        hide = set() if can_view_cost(request) else {"cost"}
        if reports.wants_excel(request):
            columns = [
                ("name", "Позиция", 40),
                ("quantity", "Количество", 12),
                ("unit", "Ед.", 8),
                ("invoices", "Счетов", 10),
                ("amount", "Выручка", 14),
            ]
            if not hide:
                columns.append(("cost", "Себестоимость", 14))
            return xlsx_response("top-items.xlsx", "Популярное", columns, rows)
        return Response(reports.as_text(rows, hide))


class AnalysisReportView(_InvoiceReport):
    """Анализ продаж (ADR-027): ?from=&to=&group=item,month&items=…&groups=…&performers=…
    &kind=&doctor=&client=&search= (&export=xlsx). Итоги по одному-двум признакам."""

    def get(self, request: Request) -> HttpResponse:
        date_from, date_to = reports.period(request)
        group_by = [g for g in str(request.query_params.get("group") or "item").split(",") if g]
        filters = analysis.filters_from(request.query_params)
        data = analysis.summary(date_from, date_to, group_by, filters)
        hide = set() if can_view_cost(request) else {"cost"}
        if reports.wants_excel(request):
            columns = [(f"label_{g['name']}", g["title"], 36) for g in data["group_by"]]
            columns += [
                ("quantity_text", "Количество", 22),
                ("lines", "Строк", 8),
                ("invoices", "Счетов", 9),
                ("clients", "Клиентов", 10),
                ("discount", "Скидка", 12),
                ("amount", "Выручка", 14),
            ]
            if not hide:
                columns.append(("cost", "Себестоимость", 14))
            rows = [
                {**row, **{f"label_{d}": label for d, label in row["labels"].items()}}
                for row in data["rows"]
            ]
            return xlsx_response("analysis.xlsx", "Анализ продаж", columns, rows)
        data["rows"] = reports.as_text(data["rows"], hide)
        data["totals"] = reports.as_text([data["totals"]], hide)[0]
        return Response(data)


class AnalysisLinesView(_InvoiceReport):
    """Строки счетов одной строки анализа: те же фильтры + key_<признак>=значение."""

    def get(self, request: Request) -> HttpResponse:
        date_from, date_to = reports.period(request)
        params = request.query_params
        key = {name[4:]: params.get(name) for name in params if name.startswith("key_")}
        data = analysis.detail(date_from, date_to, analysis.filters_from(params), key)
        hide = set() if can_view_cost(request) else {"cost"}
        if reports.wants_excel(request):
            columns = [
                ("date", "Дата", 16),
                ("number", "Счёт", 12),
                ("client_name", "Клиент", 28),
                ("pet_name", "Питомец", 16),
                ("item", "Позиция", 40),
                ("quantity", "Кол-во", 9),
                ("unit", "Ед.", 8),
                ("price", "Цена", 12),
                ("discount", "Скидка", 11),
                ("amount", "Сумма", 12),
                ("performer", "Исполнитель", 24),
            ]
            if not hide:
                columns.append(("cost", "Себестоимость", 14))
            return xlsx_response("analysis-lines.xlsx", "Строки счетов", columns, data["lines"])
        data["lines"] = reports.as_text(data["lines"], hide)
        return Response(data)


class ConsumptionReportView(_InvoiceReport):
    """Расход препаратов по месяцам (6.14 А): ?year=&path=&group=&substance=&drug_group=
    &doctor=&search= (&export=xlsx). Позиция × 12 месяцев, итог, прошлый год, %."""

    def get(self, request: Request) -> HttpResponse:
        try:
            year = int(request.query_params.get("year") or timezone.localdate().year)
        except ValueError as exc:
            raise ValidationError({"year": "Укажите год числом."}) from exc
        data = consumption.report(year, consumption.filters_from(request.query_params))
        hide = set() if can_view_cost(request) else {"cost"}
        if reports.wants_excel(request):
            names = [
                "Янв",
                "Фев",
                "Мар",
                "Апр",
                "Май",
                "Июн",
                "Июл",
                "Авг",
                "Сен",
                "Окт",
                "Ноя",
                "Дек",
            ]
            columns = [
                ("name", "Позиция", 40),
                ("group", "Группа", 18),
                ("base_unit", "Ед. учёта", 9),
            ]
            columns += [(f"m{i}", n, 8) for i, n in enumerate(names)]
            columns += [
                ("total", f"Итого {year}", 11),
                ("total_text", "Итого упаковками", 22),
                ("prev_total", f"Итого {year - 1}", 11),
                ("change", "Изм., %", 8),
                ("amount", "Выручка", 13),
            ]
            if not hide:
                columns.append(("cost", "Себестоимость", 14))
            rows = [
                {**r, **{f"m{i}": Decimal(v) for i, v in enumerate(r["months"])}}
                for r in data["rows"]
            ]
            return xlsx_response(f"rashod-{year}.xlsx", f"Расход {year}", columns, rows)
        data["rows"] = reports.as_text(data["rows"], hide)
        data["totals"] = reports.as_text([data["totals"]], hide)[0]
        data["month_amount"] = [str(m) for m in data["month_amount"]]
        return Response(data)


class DebtorsReportView(_InvoiceReport):
    """Должники (&export=xlsx)."""

    def get(self, request: Request) -> HttpResponse:
        rows = services.debtors()
        if reports.wants_excel(request):
            columns = [
                ("name", "Клиент", 36),
                ("phone", "Телефон", 18),
                ("debt", "Долг", 14),
                ("invoices", "Счетов", 10),
                ("since", "Не оплачено с", 14),
            ]
            return xlsx_response("debtors.xlsx", "Должники", columns, rows)
        return Response(reports.as_text(rows))
