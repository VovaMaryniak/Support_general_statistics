"""Спільна логіка: збереження звернень без дублів, журнал синхронізації, HTTP з повторами."""
import logging
from contextlib import contextmanager
from datetime import timedelta

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .models import Interaction, SyncLog
from .phones import normalize_phone

logger = logging.getLogger(__name__)

# Поля, які заповнює людина (картка дзвінка, класифікація). Синхронізація їх не перезаписує.
CUSTOMER_FIELDS = ("customer_name", "customer_org", "customer_position")


def http_session(total_retries: int = 4) -> requests.Session:
    """Сесія requests з повторами при 429/5xx і мережевих збоях (експоненційна пауза)."""
    retry = Retry(
        total=total_retries,
        backoff_factor=2,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET", "POST"}),
        respect_retry_after_header=True,
    )
    session = requests.Session()
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def lookup_customer(phone: str) -> dict:
    """Дані клієнта з попередніх звернень з тим самим номером (п. 6.3 ТЗ)."""
    if not phone:
        return {}
    result = {}
    previous = (
        Interaction.objects.filter(customer_phone=phone)
        .exclude(customer_name="", customer_org="", customer_position="")
        .order_by("-created_at")
        .values(*CUSTOMER_FIELDS)[:20]
    )
    for row in previous:
        for field in CUSTOMER_FIELDS:
            if field not in result and row[field]:
                result[field] = row[field]
        if len(result) == len(CUSTOMER_FIELDS):
            break
    return result


def upsert_interaction(
    source: str, external_id: str, data: dict, *, create_only=None, autofill_customer=False
):
    """Створює або оновлює звернення за (source, external_id).

    data містить лише поля, якими «володіє» джерело: вони оновлюються при кожній синхронізації.
    create_only застосовується лише при створенні (далі ці поля може правити людина).
    Повертає (interaction, created).
    """
    data = dict(data)
    if "customer_phone" in data:
        data["customer_phone"] = normalize_phone(data["customer_phone"])

    with transaction.atomic():
        obj = (
            Interaction.objects.select_for_update()
            .filter(source=source, external_id=str(external_id))
            .first()
        )
        if obj is None:
            for field, value in (create_only or {}).items():
                data.setdefault(field, value)
            if autofill_customer:
                for field, value in lookup_customer(data.get("customer_phone", "")).items():
                    if not data.get(field):
                        data[field] = value
            obj = Interaction.objects.create(source=source, external_id=str(external_id), **data)
            return obj, True

        changed = [f for f, v in data.items() if getattr(obj, f) != v]
        for field in changed:
            setattr(obj, field, data[field])
        if changed:
            obj.save(update_fields=changed + ["updated_at"])
        return obj, False


def sync_window(source: str):
    """Вікно інкрементальної синхронізації: від останнього успішного запуску з перекриттям."""
    now = timezone.now()
    last = (
        SyncLog.objects.filter(source=source, status=SyncLog.Status.SUCCESS)
        .exclude(window_end=None)
        .order_by("-window_end")
        .first()
    )
    if last:
        start = last.window_end - timedelta(minutes=settings.SYNC_OVERLAP_MINUTES)
    else:
        start = now - timedelta(days=settings.SYNC_INITIAL_DAYS)
    return start, now


@contextmanager
def sync_run(source: str, window_start=None, window_end=None):
    """Записує запуск у sync_log; помилки фіксуються в журналі й прокидаються далі."""
    log = SyncLog.objects.create(source=source, window_start=window_start, window_end=window_end)
    try:
        yield log
    except Exception as exc:
        log.status = SyncLog.Status.ERROR
        log.error = f"{type(exc).__name__}: {exc}"[:5000]
        log.finished_at = timezone.now()
        log.save()
        logger.exception("Синхронізація %s завершилась помилкою", source)
        raise
    else:
        log.status = SyncLog.Status.SUCCESS
        log.finished_at = timezone.now()
        log.save()
        logger.info(
            "Синхронізація %s: нових %s, оновлених %s", source, log.created_count, log.updated_count
        )
