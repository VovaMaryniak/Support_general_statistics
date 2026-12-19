import random
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import CallStatus, Category, Direction, Interaction, Source

DEMO_PREFIX = "demo-"
MANAGERS = ["Олена К.", "Андрій П.", "Ірина С.", "Максим Д."]
CATEGORIES = ["Налаштування", "Помилка в програмі", "Оплата", "Навчання", "Інтеграції", "Інше"]
ORGS = ["Кафе «Ранок»", "Ресторан «Дніпро»", "Піцерія «Сонце»", "Бар «Лев»", "Кав'ярня «Зерно»"]


class Command(BaseCommand):
    help = "Тестові дані для перегляду дашборду. --clear видаляє лише тестові записи."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=45)
        parser.add_argument("--clear", action="store_true")

    def handle(self, days, clear, **options):
        deleted, _ = Interaction.objects.filter(external_id__startswith=DEMO_PREFIX).delete()
        if clear:
            self.stdout.write(f"Видалено тестових записів: {deleted}")
            return
        rnd = random.Random(42)
        cats = [Category.objects.get_or_create(name=n)[0] for n in CATEGORIES]
        now = timezone.localtime()
        objs, n = [], 0
        for d in range(days):
            day = (now - timedelta(days=d)).replace(hour=9, minute=0, second=0, microsecond=0)
            weekend = day.weekday() >= 5
            for _ in range(rnd.randint(10, 25) if weekend else rnd.randint(50, 120)):
                n += 1
                ts = day + timedelta(minutes=rnd.randint(0, 9 * 60))
                if ts > now:
                    continue
                src = rnd.choices([Source.BINOTEL, Source.JIRA], weights=[65, 35])[0]
                it = Interaction(
                    source=src, external_id=f"{DEMO_PREFIX}{n}", created_at=ts,
                    manager=rnd.choice(MANAGERS), direction=Direction.INCOMING,
                    customer_org=rnd.choice(ORGS),
                )
                if src == Source.BINOTEL:
                    it.channel = "Телефон (Binotel)"
                    it.chat_id = rnd.choice(["Основна лінія", "Лінія підтримки"])
                    it.customer_phone = f"38067{rnd.randint(1000000, 9999999)}"
                    missed = rnd.random() < 0.12
                    it.status = CallStatus.MISSED if missed else CallStatus.ANSWERED
                    it.duration_sec = 0 if missed else rnd.randint(30, 900)
                    if not missed and (d > 1 or rnd.random() < 0.6):
                        it.question = "Тестове питання"
                        it.category = rnd.choice(cats)
                else:
                    it.channel = "Jira Service Management"
                    it.chat_id = rnd.choice(["SD", "SUP"])
                    it.status = rnd.choice(["Відкрито", "В роботі", "Вирішено"])
                    it.question = "Тестовий тікет"
                    it.category = rnd.choice(cats)
                objs.append(it)
        Interaction.objects.bulk_create(objs, batch_size=1000)
        self.stdout.write(self.style.SUCCESS(f"Створено тестових записів: {len(objs)}"))
