from django.core.management.base import BaseCommand

from core.integrations.excel_import import import_calls_excel


class Command(BaseCommand):
    help = "Імпорт Excel-журналу дзвінків. Повторний запуск не створює дублів."

    def add_arguments(self, parser):
        parser.add_argument("path", help="Шлях до .xlsx")
        parser.add_argument("--sheet", help="Імпортувати лише цей аркуш")
        parser.add_argument("--date", help="Дата для рядків без дати, напр. 2026-12-01")

    def handle(self, path, sheet=None, date=None, **options):
        result = import_calls_excel(path, sheet=sheet, default_date=date)
        for err in result.errors[:50]:
            self.stderr.write(err)
        if len(result.errors) > 50:
            self.stderr.write(f"... ще {len(result.errors) - 50} помилок")
        self.stdout.write(self.style.SUCCESS(
            f"Нових: {result.created}, вже було: {result.updated}, пропущено: {result.skipped}"
        ))
