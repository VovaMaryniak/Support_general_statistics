from io import BytesIO

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from core.models import Interaction, SyncLog, Source

from .stats import Filters, compute, filter_options


@login_required
def index(request):
    filters = Filters.from_request(request.GET)
    stats = compute(filters)
    last_syncs = {
        s: SyncLog.objects.filter(source=s).order_by("-started_at").first()
        for s in (Source.JIRA, Source.BINOTEL)
    }
    chart_data = {
        "daily": stats["daily"],
        "missed_daily": stats["missed_daily"],
        "by_source": stats["by_source"],
        "by_category": [
            {"label": r["category__name"] or "Без категорії", "n": r["n"]} for r in stats["by_category"]
        ],
        "by_manager": [{"label": r["manager"] or "—", "n": r["n"]} for r in stats["by_manager"]],
    }
    return render(request, "dashboard/index.html", {
        "f": filters,
        "s": stats,
        "opts": filter_options(),
        "chart_data": chart_data,
        "last_syncs": [(Source(k).label, v) for k, v in last_syncs.items()],
        "query": request.GET.urlencode(),
    })


def _autosize(ws):
    for col in ws.columns:
        width = max((len(str(c.value)) for c in col if c.value is not None), default=8)
        ws.column_dimensions[get_column_letter(col[0].column)].width = min(max(width + 2, 8), 60)


@login_required
def export_xlsx(request):
    filters = Filters.from_request(request.GET)
    stats = compute(filters)
    bold = Font(bold=True)
    wb = Workbook()

    ws = wb.active
    ws.title = "Підсумок"
    ws.append(["Період", f"{filters.date_from:%d.%m.%Y} – {filters.date_to:%d.%m.%Y}"])
    ws.append(["Усього звернень", stats["total"]])
    ws.append(["Середньо на день", stats["avg_per_day"]])
    ws.append(["Пропущені дзвінки", stats["missed"]])
    ws.append(["Дзвінки без картки", stats["without_card_count"]])
    ws.append([])
    ws.append(["Джерело", "Канал", "Чат / черга", "Звернень"])
    ws.cell(ws.max_row, 1).font = bold
    for r in stats["by_channel_chat"]:
        ws.append([r["source_label"], r["channel"], r["chat_id"], r["n"]])
    ws.append([])
    ws.append(["Менеджер", "Звернень"])
    for r in stats["by_manager"]:
        ws.append([r["manager"] or "—", r["n"]])
    _autosize(ws)

    ws = wb.create_sheet("По днях")
    ws.append(["Дата"] + [s["label"] for s in stats["daily"]["series"]] + ["Разом", "Пропущені дзвінки"])
    for i, day in enumerate(stats["daily"]["labels"]):
        values = [s["data"][i] for s in stats["daily"]["series"]]
        ws.append([day] + values + [sum(values), stats["missed_daily"][i]])
    _autosize(ws)

    ws = wb.create_sheet("Звернення")
    headers = ["Дата і час", "Джерело", "Канал", "Чат / черга", "Напрям", "Статус", "Менеджер",
               "Заклад", "Посада", "ПІБ", "Телефон", "Питання", "Категорія", "Коментар",
               "Тривалість, с", "ID", "Посилання"]
    ws.append(headers)
    for c in ws[1]:
        c.font = bold
    qs = filters.apply(Interaction.objects.select_related("category")).order_by("created_at")
    tz = timezone.get_current_timezone()
    for it in qs.iterator(chunk_size=2000):
        ws.append([
            it.created_at.astimezone(tz).replace(tzinfo=None), it.get_source_display(), it.channel,
            it.chat_id, it.get_direction_display(), it.status, it.manager, it.customer_org,
            it.customer_position, it.customer_name, it.customer_phone, it.question,
            it.category.name if it.category else "", it.comment, it.duration_sec, it.external_id, it.url,
        ])
    for cell in ws["A"][1:]:
        cell.number_format = "dd.mm.yyyy hh:mm"
    _autosize(ws)
    ws.freeze_panes = "A2"

    buf = BytesIO()
    wb.save(buf)
    name = f"zvernennia_{filters.date_from:%Y%m%d}-{filters.date_to:%Y%m%d}.xlsx"
    resp = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    resp["Content-Disposition"] = f'attachment; filename="{name}"'
    return resp
