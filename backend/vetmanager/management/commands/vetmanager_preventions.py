"""Перенести прививки из VetManager в профилактику питомцев.

python manage.py vetmanager_preventions          — перенести (повторный запуск добавит только новые)
python manage.py vetmanager_preventions --undo   — убрать всё, что перенесено этой командой

VetManager отдаёт прививки по одному питомцу, поэтому перенос идёт долго (минуты) —
он запускается из терминала, а не кнопкой на экране переноса.
"""

from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from vetmanager import services
from vetmanager.models import Imported


class Command(BaseCommand):
    help = "Перенести прививки из VetManager в профилактику питомцев."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--undo", action="store_true", help="Убрать перенесённые прививки")

    def handle(self, *args: Any, **options: Any) -> None:
        from medical.models import Prevention

        if options["undo"]:
            with transaction.atomic():
                links = Imported.objects.filter(kind="prevention")
                deleted, _ = Prevention.objects.filter(
                    pk__in=links.values_list("target_id", flat=True)
                ).delete()
                links.delete()
            self.stdout.write(f"Убрано перенесённых прививок: {deleted}.")
            return
        try:
            result = services.import_preventions(progress=self.stdout.write)
        except services.VetManagerError as error:
            raise CommandError(str(error)) from error
        self.stdout.write(f"\nПрививки: {result.text}")
        for line in result.errors[:30]:
            self.stdout.write(f"  ! {line}")
        if len(result.errors) > 30:
            self.stdout.write(f"  … и ещё {len(result.errors) - 30}")
