"""Склад: модели данных.

Таблицы модуля — его личное дело: другие модули в них не пишут (PROJECT_PLAN, 4.3).

Остаток не хранится — он считается из журнала движений (ADR-004) в базовых единицах
товара (ADR-006). Каждый приход создаёт партии (ADR-007): серия, срок, закупочная цена.
"""

from django.conf import settings
from django.db import models

from core.fields import MoneyField, QuantityField
from core.models import BaseModel, Directory, Document, LedgerEntry, LineModel


class Warehouse(Directory):
    """Склад. По счетам товар списывается только со складов реализации (оперативный),
    склад хранения (основной) пополняет их перемещениями.

    access_roles — какие роли видят склад (остатки, документы, отчёты). Пусто — все,
    у кого есть право на склад.
    """

    class Kind(models.TextChoices):
        SALE = "sale", "реализация"
        STORAGE = "storage", "хранение"
        # Склад отделения — создаётся сам у каждого отделения (ADR-024). Виден только в разделе
        # «Отделения»: выдача с основного склада, остатки, пересчёт. В счетах, медкарте,
        # общих остатках, отчётах и выборе склада его нет.
        DEPARTMENT = "department", "отделение"

    kind = models.CharField("тип", max_length=10, choices=Kind.choices, default=Kind.SALE)
    responsible = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="ответственный",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )

    access_roles = models.ManyToManyField(
        "auth.Group",
        verbose_name="видят роли",
        blank=True,
        related_name="+",
        help_text="Пусто — склад видят все, у кого есть право на склад",
    )

    class Meta(Directory.Meta):
        verbose_name = "склад"
        verbose_name_plural = "склады"


class Department(Directory):
    """Отделение клиники (хирургия, стационар, терапия, приёмная).

    У отделения свой склад (warehouse, тип «отделение», ADR-024): материалы выдаются на него
    с основного склада, остатки периодически пересчитываются, разница — расход отделения.
    """

    responsible = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="ответственный",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    warehouse = models.OneToOneField(
        Warehouse,
        verbose_name="склад отделения",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        editable=False,
        related_name="department",
    )

    class Meta(Directory.Meta):
        verbose_name = "отделение"
        verbose_name_plural = "отделения"
        permissions = [
            ("count_department", "Отделения: вносить остатки (пересчёт)"),
            (
                "manage_department",
                "Отделения: нормы, контроль выдачи и пересчёта (предупреждения)",
            ),
        ]


class DepartmentNorm(BaseModel):
    """Норма материала в отделении (в единицах учёта): ниже — пора выдать.

    Задаёт тот, у кого особое право «Отделения: нормы…» (главный администратор).
    """

    department = models.ForeignKey(
        Department, verbose_name="отделение", on_delete=models.PROTECT, related_name="norms"
    )
    item = models.ForeignKey(
        "catalog.Item", verbose_name="товар", on_delete=models.PROTECT, related_name="+"
    )
    norm_qty = QuantityField("норма, в единицах учёта")

    class Meta:
        default_permissions = ()  # особое право отделения
        verbose_name = "норма отделения"
        verbose_name_plural = "нормы отделений"
        constraints = [
            models.UniqueConstraint(
                fields=["department", "item"],
                condition=models.Q(is_deleted=False),
                name="inventory_departmentnorm_unique",
            )
        ]

    def __str__(self) -> str:
        return f"{self.department}: {self.item} — {self.norm_qty}"


class Manufacturer(Directory):
    class Meta(Directory.Meta):
        verbose_name = "производитель"
        verbose_name_plural = "производители"


class StockDocument(Document):
    """Складской документ: приход, расход (списание), перемещение, инвентаризация,
    возврат поставщику.

    Один вид модели на все складские документы (DRY): у них общий жизненный цикл —
    черновик → выполнен → откат (ADR-005), различается только то, что делает выполнение.
    """

    class Kind(models.TextChoices):
        RECEIPT = "receipt", "приход"
        WRITE_OFF = "write_off", "расход"
        TRANSFER = "transfer", "перемещение"
        INVENTORY = "inventory", "инвентаризация"
        RETURN = "return", "возврат поставщику"

    kind = models.CharField("вид", max_length=10, choices=Kind.choices)
    warehouse = models.ForeignKey(
        Warehouse, verbose_name="склад", on_delete=models.PROTECT, related_name="+"
    )
    target_warehouse = models.ForeignKey(
        Warehouse,
        verbose_name="на склад",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    counterparty = models.ForeignKey(
        "core.Counterparty",
        verbose_name="поставщик",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    supplier_number = models.CharField("№ накладной поставщика", max_length=50, blank=True)
    supplier_date = models.DateField("дата накладной поставщика", null=True, blank=True)
    reason = models.CharField("причина списания", max_length=200, blank=True)
    # Списание расходных материалов «на отделение» — для отчёта «Расход по отделениям».
    department = models.ForeignKey(
        Department,
        verbose_name="отделение",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )

    # Ввод остатков по списку из старого файла склада (inventory.checklist): строки файла,
    # сопоставленные с прайсом. Хранится с черновиком — пересчёт идёт не один день.
    checklist = models.JSONField("список из файла", default=list, blank=True)
    checklist_name = models.CharField("файл списка", max_length=200, blank=True)

    class Meta(Document.Meta):
        permissions = [
            ("rollback_stockdocument", "Откатывать выполненные складские документы"),
            # ADR-030: видны закупочные цены, меняются цены продажи.
            ("manage_prices", "Цены: пересмотр после приходов и правила наценки"),
        ]
        verbose_name = "складской документ"
        verbose_name_plural = "складские документы"
        # Нумерация своя у каждого вида: приход № K1-000001 и расход № K1-000001 — разные.
        constraints = [
            models.UniqueConstraint(
                fields=["kind", "number"], name="inventory_stockdocument_unique_number"
            )
        ]

    @property
    def doc_type(self) -> str:  # type: ignore[override]
        # У каждого вида документа своя нумерация.
        return f"stock_{self.kind}"

    def on_execute(self) -> None:
        from inventory import services

        services.execute_stock_document(self)

    def on_rollback(self) -> None:
        from inventory import services

        services.rollback_stock_document(self)

    def change_stamp(self) -> str:
        """Отметка изменений документа (ADR-029): версия шапки и последнее изменение строк.

        Строки меняются операциями без версии документа — так длинная инвентаризация
        не переписывает шапку на каждую строку, а страница просмотра всё равно видит изменения.
        """
        last = (
            StockLine.history.filter(document_id=self.pk)
            .order_by("-history_id")
            .values_list("history_id", flat=True)
            .first()
        )
        return f"{self.version}.{last or 0}"


class StockLine(LineModel):
    """Строка складского документа. Количество вводится в любой единице товара."""

    document = models.ForeignKey(StockDocument, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey(
        "catalog.Item", verbose_name="товар", on_delete=models.PROTECT, related_name="+"
    )
    item_unit = models.ForeignKey(
        "catalog.ItemUnit", verbose_name="единица", on_delete=models.PROTECT, related_name="+"
    )
    quantity = QuantityField("количество")
    qty_base = QuantityField("в единицах учёта", editable=False, default=0)
    # Инвентаризация: сколько было по учёту на момент заполнения (в единицах учёта);
    # quantity / qty_base — сколько насчитали.
    qty_expected = QuantityField("по учёту", null=True, blank=True)
    # Приход: закупочная цена за единицу строки, НДС, серия, срок, производитель.
    price = MoneyField("цена за единицу", null=True, blank=True)
    vat_percent = models.DecimalField(
        "НДС, %", max_digits=5, decimal_places=2, null=True, blank=True
    )
    series = models.CharField("серия", max_length=50, blank=True)
    expiry_date = models.DateField("срок годности", null=True, blank=True)
    manufacturer = models.ForeignKey(
        Manufacturer, verbose_name="производитель", on_delete=models.PROTECT, null=True, blank=True
    )
    # Расход и перемещение: партия (пусто — списать по сроку годности, старые первыми).
    # Приход: партия, созданная при выполнении.
    batch = models.ForeignKey(
        "Batch",
        verbose_name="партия",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    # Приход: цена продажи товара пересмотрена от этой закупочной цены за единицу строки
    # (ADR-030). Обычно равна price; другая — если price со скидкой, а цену считали от обычной.
    # Пусто — по этому приходу цену ещё не пересматривали.
    reviewed_price = MoneyField("цена пересмотрена от", null=True, blank=True, editable=False)
    # Порядок строк: больше — выше. Последняя добавленная (или отсканированная) — первой,
    # и после перезагрузки тоже (core.lines: новая строка и «наверх» получают следующий номер).
    position = models.PositiveIntegerField(default=0)
    # Строка списка из файла, из которой появилась эта строка (номер строки в файле).
    checklist_row = models.PositiveIntegerField("строка файла", null=True, blank=True)

    class Meta:
        verbose_name = "строка складского документа"
        verbose_name_plural = "строки складских документов"
        default_permissions = ()  # часть документа
        ordering = ["-position", "-id"]

    def __str__(self) -> str:
        return f"{self.item} × {self.quantity}"


class Batch(BaseModel):
    """Партия товара: из какого прихода, серия, срок годности, закупочная цена."""

    item = models.ForeignKey(
        "catalog.Item", verbose_name="товар", on_delete=models.PROTECT, related_name="+"
    )
    receipt_line = models.OneToOneField(
        StockLine, on_delete=models.PROTECT, null=True, blank=True, related_name="created_batch"
    )
    series = models.CharField("серия", max_length=50, blank=True)
    expiry_date = models.DateField("срок годности", null=True, blank=True, db_index=True)
    manufacturer = models.ForeignKey(
        Manufacturer, verbose_name="производитель", on_delete=models.PROTECT, null=True, blank=True
    )
    cost_per_base = MoneyField("закупочная цена за единицу учёта")
    vat_percent = models.DecimalField(
        "НДС, %", max_digits=5, decimal_places=2, null=True, blank=True
    )
    received_at = models.DateTimeField("поступила")

    class Meta:
        verbose_name = "партия"
        verbose_name_plural = "партии"
        ordering = ["expiry_date", "received_at"]

    def __str__(self) -> str:
        expiry = f" до {self.expiry_date:%m.%Y}" if self.expiry_date else ""
        return f"{self.series or 'без серии'}{expiry}"


class StockMovement(LedgerEntry):
    """Движение товара: + приход, − расход, в базовых единицах, со своей себестоимостью."""

    amount_fields = ("qty_base",)

    item = models.ForeignKey("catalog.Item", on_delete=models.PROTECT, related_name="+")
    batch = models.ForeignKey(
        Batch, on_delete=models.PROTECT, null=True, blank=True, related_name="movements"
    )
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="+")
    qty_base = QuantityField("количество (± в единицах учёта)")
    cost_per_base = MoneyField("себестоимость единицы учёта", default=0)

    class Meta(LedgerEntry.Meta):
        verbose_name = "движение товара"
        verbose_name_plural = "остатки и движения товаров"
        indexes = [
            *LedgerEntry.Meta.indexes,
            models.Index(fields=["item", "warehouse", "batch"]),
        ]

    def __str__(self) -> str:
        return f"{self.item}: {self.qty_base:+}"


class MinStock(BaseModel):
    """Минимальный остаток товара: ниже — пора заказывать. Склад пуст — по всем складам."""

    item = models.ForeignKey(
        "catalog.Item", verbose_name="товар", on_delete=models.PROTECT, related_name="+"
    )
    warehouse = models.ForeignKey(
        Warehouse,
        verbose_name="склад",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    min_qty = QuantityField("минимум, в единицах учёта")

    class Meta:
        verbose_name = "минимальный остаток"
        verbose_name_plural = "минимальные остатки"
        constraints = [
            models.UniqueConstraint(
                fields=["item", "warehouse"],
                condition=models.Q(is_deleted=False),
                name="inventory_minstock_unique",
            )
        ]

    def __str__(self) -> str:
        return f"{self.item}: {self.min_qty}"


def default_markup_tiers() -> list[dict[str, str | None]]:
    """Наценка по закупочной цене упаковки — ступени задала клиника (30.12.2026)."""
    return [
        {"up_to": "200", "percent": "100"},
        {"up_to": "500", "percent": "90"},
        {"up_to": None, "percent": "80"},
    ]


class PricingSettings(BaseModel):
    """Правила формирования цен (ADR-030). Одна запись на систему."""

    # [{"up_to": "200", "percent": "100"}, …, {"up_to": null, "percent": "80"}]: до 200 — 100 %.
    tiers = models.JSONField("наценка по цене упаковки", default=default_markup_tiers)
    part_percent = models.DecimalField(
        "надбавка при продаже частью упаковки, %", max_digits=5, decimal_places=2, default=0
    )
    # [{"unit": "амп.", "price": "100"}]: дешевле не предлагать.
    min_prices = models.JSONField("минимальная цена единицы", default=list, blank=True)
    rounding = MoneyField("округлять вверх до", default=10)
    threshold_percent = models.DecimalField(
        "напоминать, если закупка изменилась на, %", max_digits=5, decimal_places=2, default=5
    )
    remind_days = models.PositiveSmallIntegerField("напоминать раз в N дней", default=7)
    # id товаров без цены, которые отдельно не продают (бинты, перчатки): не напоминать.
    not_sold = models.JSONField("не продаём отдельно", default=list, blank=True, editable=False)
    # Кто нажал «Напомнить позже»: {id сотрудника: до какого момента не показывать}.
    snoozed = models.JSONField("отложенные напоминания", default=dict, blank=True, editable=False)

    class Meta:
        verbose_name = "правила цен"
        verbose_name_plural = "правила цен"
        default_permissions = ()  # особое право inventory.manage_prices

    def __str__(self) -> str:
        return "Правила цен"
