from django.apps import AppConfig


class BillingConfig(AppConfig):
    name = "billing"
    verbose_name = "Счета"

    def ready(self) -> None:
        from billing import services
        from billing.models import Invoice
        from core.events import document_executed
        from core.printing import register_kind

        def use_advance(sender, document, **kwargs):  # type: ignore[no-untyped-def]
            # Аванс клиента сразу оплачивает новый счёт (как в VetManager).
            services.allocate_credit(document.client_id, [document.pk])

        document_executed.connect(use_advance, sender=Invoice, dispatch_uid="billing_use_advance")

        from core.events import items_merging, units_removing

        items_merging.connect(
            lambda sender, merge, **kw: services.merge_items(merge),
            weak=False, dispatch_uid="billing_merge_items",
        )  # fmt: skip
        units_removing.connect(
            lambda sender, units, **kw: services.units_in_drafts(units),
            weak=False, dispatch_uid="billing_units_removing",
        )  # fmt: skip

        register_kind(
            "invoice",
            "Счёт",
            variables={
                "invoice.number": "Номер",
                "invoice.date": "Дата (datetime)",
                "invoice.subtotal": "Сумма без скидки",
                "invoice.discount": "Скидка",
                "invoice.total": "К оплате",
                "invoice.status": "Статус",
                "client.full_name": "Клиент",
                "pet.name": "Питомец",
                "doctor.short_name": "Врач",
                "lines": "Строки: name, unit, quantity, price, discount, amount, composition "
                "(состав комбинации — по режиму печати: name, quantity, price, amount)",
            },
            sample=services.sample_print_context,
        )
