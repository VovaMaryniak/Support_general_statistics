import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.sync import SYNCERS, run_all


class Command(BaseCommand):
    help = "Синхронізація звернень із джерел (Jira, Binotel). --loop для постійної роботи."

    def add_arguments(self, parser):
        parser.add_argument("sources", nargs="*",
                            help=f"Які джерела: {', '.join(SYNCERS)} (за замовчуванням усі увімкнені в .env)")
        parser.add_argument("--loop", action="store_true", help="Повторювати кожні SYNC_INTERVAL_MINUTES")

    def handle(self, sources, loop=False, **options):
        unknown = set(sources) - set(SYNCERS)
        if unknown:
            raise CommandError(f"Невідомі джерела: {', '.join(sorted(unknown))}")
        while True:
            results = run_all(only=sources or None)
            if not results:
                self.stdout.write("Жодне джерело не увімкнене (JIRA_ENABLED / BINOTEL_ENABLED)")
            for name, res in results.items():
                if isinstance(res, Exception):
                    self.stderr.write(f"{name}: ПОМИЛКА {res}")
                else:
                    self.stdout.write(f"{name}: нових {res.created_count}, оновлених {res.updated_count}")
            if not loop:
                break
            time.sleep(settings.SYNC_INTERVAL_MINUTES * 60)
