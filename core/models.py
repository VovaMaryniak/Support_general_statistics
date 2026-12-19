from django.db import models
from django.db.models import Q


class Source(models.TextChoices):
    JIRA = "jira", "Jira Service Management"
    BINOTEL = "binotel", "Binotel (дзвінки)"
    OUTLOOK = "outlook", "Outlook"
    TELEGRAM = "telegram", "Telegram"
    VIBER = "viber", "Viber"
    EXCEL = "excel", "Excel (імпорт дзвінків)"
    MANUAL = "manual", "Ручна фіксація"


class Direction(models.TextChoices):
    INCOMING = "in", "Вхідне"
    OUTGOING = "out", "Вихідне"


class CallStatus:
    """Значення поля status для дзвінків."""

    ANSWERED = "answered"
    MISSED = "missed"


class Category(models.Model):
    name = models.CharField("Назва", max_length=200, unique=True)
    is_active = models.BooleanField("Активна", default=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Категорія"
        verbose_name_plural = "Категорії"

    def __str__(self):
        return self.name


class InteractionQuerySet(models.QuerySet):
    def countable(self):
        """Звернення, що входять у статистику (п. 5 ТЗ).

        Не рахуються: вихідні дзвінки та пропущені дзвінки (їх показуємо окремо).
        """
        return self.exclude(direction=Direction.OUTGOING).exclude(
            source=Source.BINOTEL, status=CallStatus.MISSED
        )

    def missed_calls(self):
        return self.filter(
            source=Source.BINOTEL, direction=Direction.INCOMING, status=CallStatus.MISSED
        )

    def calls_without_card(self):
        """Прийняті вхідні дзвінки, для яких менеджер ще не заповнив картку."""
        return self.filter(
            source=Source.BINOTEL, direction=Direction.INCOMING, status=CallStatus.ANSWERED
        ).filter(Q(question="") & Q(category__isnull=True))


class Interaction(models.Model):
    source = models.CharField("Джерело", max_length=20, choices=Source.choices, db_index=True)
    channel = models.CharField("Канал", max_length=200, blank=True, db_index=True)
    chat_id = models.CharField("Чат / черга", max_length=200, blank=True, db_index=True)
    direction = models.CharField(
        "Напрям", max_length=3, choices=Direction.choices, default=Direction.INCOMING
    )
    created_at = models.DateTimeField("Час звернення", db_index=True)

    customer_name = models.CharField("ПІБ", max_length=300, blank=True)
    customer_phone = models.CharField("Телефон", max_length=32, blank=True, db_index=True)
    customer_org = models.CharField("Заклад", max_length=300, blank=True)
    customer_position = models.CharField("Посада", max_length=200, blank=True)

    manager = models.CharField("Менеджер", max_length=200, blank=True, db_index=True)
    question = models.TextField("Питання", blank=True)
    category = models.ForeignKey(
        Category, verbose_name="Категорія", null=True, blank=True, on_delete=models.SET_NULL
    )
    comment = models.TextField("Коментар", blank=True)
    status = models.CharField("Статус", max_length=100, blank=True)
    duration_sec = models.PositiveIntegerField("Тривалість, с", null=True, blank=True)

    external_id = models.CharField("Зовнішній ID", max_length=200)
    url = models.URLField("Посилання на джерело", max_length=500, blank=True)
    raw_text = models.TextField("Текст", blank=True)

    synced_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = InteractionQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Звернення"
        verbose_name_plural = "Звернення"
        constraints = [
            models.UniqueConstraint(
                fields=["source", "external_id"], name="uniq_interaction_source_external_id"
            )
        ]
        indexes = [models.Index(fields=["source", "created_at"])]

    def __str__(self):
        return f"{self.get_source_display()} {self.external_id} ({self.created_at:%Y-%m-%d %H:%M})"


class ImprovementIdea(models.Model):
    """Побажання щодо покращень (наповнюється на етапі 5)."""

    class Kind(models.TextChoices):
        BUG = "bug", "Баг"
        WISH = "wish", "Побажання"
        COMPLAINT = "complaint", "Скарга"
        QUESTION = "question", "Питання"

    interaction = models.ForeignKey(
        Interaction, null=True, blank=True, on_delete=models.SET_NULL, related_name="ideas"
    )
    kind = models.CharField("Тип", max_length=20, choices=Kind.choices, blank=True)
    summary = models.TextField("Підсумок", blank=True)
    product_area = models.CharField("Розділ продукту", max_length=200, blank=True)
    source_text = models.TextField("Текст (знеособлений)", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Побажання"
        verbose_name_plural = "Побажання"


class SyncLog(models.Model):
    class Status(models.TextChoices):
        RUNNING = "running", "Виконується"
        SUCCESS = "success", "Успішно"
        ERROR = "error", "Помилка"

    source = models.CharField("Джерело", max_length=20, choices=Source.choices, db_index=True)
    started_at = models.DateTimeField("Початок", auto_now_add=True)
    finished_at = models.DateTimeField("Кінець", null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.RUNNING)
    window_start = models.DateTimeField("Вікно з", null=True, blank=True)
    window_end = models.DateTimeField("Вікно по", null=True, blank=True)
    created_count = models.PositiveIntegerField("Нових", default=0)
    updated_count = models.PositiveIntegerField("Оновлених", default=0)
    error = models.TextField("Помилка", blank=True)

    class Meta:
        ordering = ["-started_at"]
        verbose_name = "Журнал синхронізації"
        verbose_name_plural = "Журнал синхронізації"

    def __str__(self):
        return f"{self.source} {self.started_at:%Y-%m-%d %H:%M} {self.status}"
