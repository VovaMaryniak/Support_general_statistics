"""Імпорт чинного Excel-журналу дзвінків (етап 1).

Колонки шукаються за назвою в рядку заголовків (без урахування регістру та зайвих пробілів).
Повторний імпорт того самого файлу не створює дублів: ID рядка — хеш його вмісту.
"""
import hashlib
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, time

from django.utils import timezone
from openpyxl import load_workbook

from core.models import Category, Direction, Source
from core.phones import normalize_phone
from core.services import upsert_interaction

logger = logging.getLogger(__name__)

# Поле моделі -> можливі назви колонок у файлі
COLUMN_ALIASES = {
    "date": ["дата", "дата дзвінка", "дата звернення", "дата та час", "дата і час"],
    "time": ["час", "час дзвінка"],
    "customer_org": ["заклад", "організація", "клієнт", "компанія"],
    "customer_position": ["посада"],
    "customer_name": ["піб", "п.і.б.", "п.і.б", "прізвище ім'я", "контактна особа", "ім'я"],
    "customer_phone": ["номер телефону", "телефон", "номер", "тел."],
    "manager": ["менеджер", "співробітник", "відповідальний"],
    "question": ["питання", "суть звернення", "запит"],
    "category": ["категорія", "тип звернення", "тема"],
    "comment": ["коментар", "примітка", "коментарі"],
}

TEXT_FIELDS = ("customer_org", "customer_position", "customer_name", "manager", "question", "comment")


def _norm(value) -> str:
    return " ".join(str(value or "").replace("’", "'").replace("`", "'").split()).strip().lower()


@dataclass
class ImportResult:
    created: int = 0
    updated: int = 0
    skipped: int = 0
    errors: list = field(default_factory=list)


def detect_columns(header_row):
    mapping = {}
    for idx, cell in enumerate(header_row):
        name = _norm(cell).rstrip(":")
        for target, aliases in COLUMN_ALIASES.items():
            if target not in mapping and name in aliases:
                mapping[target] = idx
    return mapping


def find_header(rows, max_scan=10):
    """Шукає рядок заголовків серед перших рядків аркуша."""
    for i, row in enumerate(rows[:max_scan]):
        mapping = detect_columns(row)
        if "customer_phone" in mapping or ("question" in mapping and "manager" in mapping):
            return i, mapping
    return None, {}


def parse_datetime(date_value, time_value=None):
    if date_value in (None, ""):
        return None
    if isinstance(date_value, datetime):
        dt = date_value
    elif isinstance(date_value, date):
        dt = datetime.combine(date_value, time.min)
    else:
        text = str(date_value).strip()
        dt = None
        for fmt in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y", "%Y-%m-%d %H:%M:%S",
                    "%Y-%m-%d %H:%M", "%Y-%m-%d", "%d/%m/%Y", "%d.%m.%y"):
            try:
                dt = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        if dt is None:
            raise ValueError(f"не вдалося розібрати дату «{text}»")
    if time_value not in (None, "") and dt.time() == time.min:
        if isinstance(time_value, time):
            dt = datetime.combine(dt.date(), time_value)
        elif isinstance(time_value, datetime):
            dt = datetime.combine(dt.date(), time_value.time())
        else:
            for fmt in ("%H:%M:%S", "%H:%M"):
                try:
                    dt = datetime.combine(dt.date(), datetime.strptime(str(time_value).strip(), fmt).time())
                    break
                except ValueError:
                    continue
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt)
    return dt


def import_calls_excel(path, *, default_date=None, sheet=None) -> ImportResult:
    result = ImportResult()
    wb = load_workbook(path, read_only=True, data_only=True)
    sheets = [wb[sheet]] if sheet else wb.worksheets
    for ws in sheets:
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        header_idx, cols = find_header(rows)
        if header_idx is None:
            logger.info("Аркуш «%s»: заголовків не знайдено, пропускаю", ws.title)
            continue
        if "date" not in cols and default_date is None:
            result.errors.append(f"Аркуш «{ws.title}»: немає колонки з датою (вкажіть --date)")
            continue

        for offset, row in enumerate(rows[header_idx + 1:], start=header_idx + 2):
            def cell(key):
                i = cols.get(key)
                return row[i] if i is not None and i < len(row) else None

            if all(v in (None, "") for v in row):
                continue
            try:
                created_at = parse_datetime(cell("date"), cell("time")) if "date" in cols else None
                if created_at is None:
                    if default_date is None:
                        result.skipped += 1
                        result.errors.append(f"«{ws.title}» рядок {offset}: порожня дата")
                        continue
                    created_at = parse_datetime(default_date)

                data = {f: str(cell(f) or "").strip() for f in TEXT_FIELDS}
                data["customer_phone"] = normalize_phone(cell("customer_phone"))
                data["created_at"] = created_at
                data["channel"] = "Телефон (Excel)"
                data["direction"] = Direction.INCOMING
                category_name = str(cell("category") or "").strip()
                if category_name:
                    data["category"], _ = Category.objects.get_or_create(name=category_name)

                key = "|".join(
                    [ws.title, created_at.isoformat(), data["customer_phone"]]
                    + [_norm(data[f]) for f in TEXT_FIELDS]
                    + [_norm(category_name)]
                )
                external_id = hashlib.sha1(key.encode("utf-8")).hexdigest()
                _, created = upsert_interaction(Source.EXCEL, external_id, data)
                if created:
                    result.created += 1
                else:
                    result.updated += 1
            except Exception as exc:  # один поганий рядок не зупиняє імпорт
                result.skipped += 1
                result.errors.append(f"«{ws.title}» рядок {offset}: {exc}")
    wb.close()
    return result
