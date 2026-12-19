"""Підрахунок статистики для дашборду та експорту."""
from dataclasses import dataclass
from datetime import date, timedelta

from django.db.models import Count
from django.db.models.functions import TruncDate, TruncMonth
from django.utils import timezone

from core.models import Category, Interaction, Source


@dataclass
class Filters:
    date_from: date
    date_to: date
    source: str = ""
    channel: str = ""
    manager: str = ""
    category: str = ""

    @classmethod
    def from_request(cls, params):
        today = timezone.localdate()

        def parse(name, default):
            try:
                return date.fromisoformat(params.get(name, ""))
            except ValueError:
                return default

        date_from = parse("date_from", today.replace(day=1))
        date_to = parse("date_to", today)
        if date_from > date_to:
            date_from, date_to = date_to, date_from
        return cls(
            date_from=date_from,
            date_to=date_to,
            source=params.get("source", ""),
            channel=params.get("channel", ""),
            manager=params.get("manager", ""),
            category=params.get("category", ""),
        )

    @property
    def days(self):
        return (self.date_to - self.date_from).days + 1

    def apply(self, qs):
        qs = qs.filter(created_at__date__gte=self.date_from, created_at__date__lte=self.date_to)
        if self.source:
            qs = qs.filter(source=self.source)
        if self.channel:
            qs = qs.filter(channel=self.channel)
        if self.manager:
            qs = qs.filter(manager=self.manager)
        if self.category == "none":
            qs = qs.filter(category__isnull=True)
        elif self.category:
            qs = qs.filter(category_id=self.category)
        return qs


def _grouped(qs, *fields, limit=None):
    rows = qs.values(*fields).annotate(n=Count("id")).order_by("-n", *fields)
    return list(rows[:limit] if limit else rows)


def compute(filters: Filters) -> dict:
    base = filters.apply(Interaction.objects.all())
    counted = base.countable()
    total = counted.count()

    daily_rows = (
        counted.annotate(day=TruncDate("created_at"))
        .values("day", "source")
        .annotate(n=Count("id"))
        .order_by("day")
    )
    days = [filters.date_from + timedelta(days=i) for i in range(filters.days)]
    labels = dict(Source.choices)
    per_source = {}
    for row in daily_rows:
        per_source.setdefault(row["source"], {})[row["day"]] = row["n"]
    daily = {
        "labels": [d.isoformat() for d in days],
        "series": [
            {"label": labels.get(src, src), "data": [vals.get(d, 0) for d in days]}
            for src, vals in sorted(per_source.items())
        ],
    }

    missed_daily_rows = (
        base.missed_calls().annotate(day=TruncDate("created_at")).values("day").annotate(n=Count("id"))
    )
    missed_map = {r["day"]: r["n"] for r in missed_daily_rows}

    by_source = [
        {"label": labels.get(r["source"], r["source"]), "n": r["n"]} for r in _grouped(counted, "source")
    ]
    by_channel_chat = _grouped(counted, "source", "channel", "chat_id")
    for r in by_channel_chat:
        r["source_label"] = labels.get(r["source"], r["source"])
    by_manager = _grouped(counted, "manager")
    by_category = _grouped(counted, "category__name", limit=10)

    monthly = list(
        counted.annotate(month=TruncMonth("created_at"))
        .values("month")
        .annotate(n=Count("id"))
        .order_by("month")
    )

    return {
        "total": total,
        "avg_per_day": round(total / filters.days, 1) if filters.days else 0,
        "missed": base.missed_calls().count(),
        "missed_daily": [missed_map.get(d, 0) for d in days],
        "without_card_count": base.calls_without_card().count(),
        "without_card": list(base.calls_without_card().order_by("-created_at")[:20]),
        "daily": daily,
        "by_source": by_source,
        "by_channel_chat": by_channel_chat,
        "by_manager": by_manager,
        "by_category": by_category,
        "monthly": monthly,
    }


def filter_options():
    qs = Interaction.objects.all()
    return {
        "sources": Source.choices,
        "channels": list(qs.exclude(channel="").values_list("channel", flat=True).distinct().order_by("channel")),
        "managers": list(qs.exclude(manager="").values_list("manager", flat=True).distinct().order_by("manager")),
        "categories": list(Category.objects.filter(is_active=True).values_list("id", "name")),
    }
