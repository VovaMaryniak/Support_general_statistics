"""Binotel: історія вхідних дзвінків через API 4.0.

POST {API_URL}/stats/incoming-calls-for-period.json  з тілом {key, secret, startTime, stopTime}.
Часові мітки — Unix time. Період ріжемо на шматки до доби.
Формат відповіді звірити з реальними даними після отримання ключа.
"""
import logging
from datetime import datetime, timedelta, timezone as dt_timezone

from django.conf import settings

from core.models import CallStatus, Direction, Source
from core.services import http_session, sync_run, sync_window, upsert_interaction

logger = logging.getLogger(__name__)

MAX_CHUNK = timedelta(hours=24)


class BinotelError(RuntimeError):
    pass


class BinotelClient:
    def __init__(self, cfg=None, session=None):
        self.cfg = cfg or settings.BINOTEL
        if not self.cfg["KEY"] or not self.cfg["SECRET"]:
            raise BinotelError("Не задано BINOTEL_KEY або BINOTEL_SECRET")
        self.session = session or http_session()

    def _post(self, method: str, payload: dict) -> dict:
        body = {"key": self.cfg["KEY"], "secret": self.cfg["SECRET"], **payload}
        resp = self.session.post(f"{self.cfg['API_URL']}/{method}.json", json=body, timeout=60)
        resp.raise_for_status()
        data = resp.json()
        if data.get("status") != "success":
            raise BinotelError(f"Binotel {method}: {data.get('code')} {data.get('message')}")
        return data

    def incoming_calls(self, start: datetime, end: datetime):
        cursor = start
        while cursor < end:
            chunk_end = min(cursor + MAX_CHUNK, end)
            data = self._post(
                "stats/incoming-calls-for-period",
                {"startTime": int(cursor.timestamp()), "stopTime": int(chunk_end.timestamp())},
            )
            details = data.get("callDetails") or {}
            yield from details.values() if isinstance(details, dict) else details
            cursor = chunk_end


def call_to_interaction(call: dict):
    """Повертає (data, create_only): дані дзвінка та поля, що задаються лише при створенні."""
    disposition = str(call.get("disposition", "")).upper()
    billsec = int(call.get("billsec") or 0)
    answered = disposition == "ANSWER" and billsec > 0
    employee = call.get("employeeData") or {}
    customer = call.get("customerData") or {}
    line = call.get("pbxNumberData") or {}
    data = {
        "channel": "Телефон (Binotel)",
        "chat_id": line.get("name") or line.get("number") or "",
        "direction": Direction.OUTGOING if str(call.get("callType")) == "1" else Direction.INCOMING,
        "created_at": datetime.fromtimestamp(int(call["startTime"]), tz=dt_timezone.utc),
        "customer_phone": call.get("externalNumber", ""),
        "manager": employee.get("name", ""),
        "status": CallStatus.ANSWERED if answered else CallStatus.MISSED,
        "duration_sec": billsec,
    }
    create_only = {"customer_name": customer["name"]} if customer.get("name") else {}
    return data, create_only


def sync_binotel(client=None):
    start, end = sync_window(Source.BINOTEL)
    with sync_run(Source.BINOTEL, start, end) as log:
        client = client or BinotelClient()
        for call in client.incoming_calls(start, end):
            call_id = call.get("generalCallID") or call.get("callID")
            if not call_id:
                logger.warning("Binotel: дзвінок без ID пропущено: %s", call)
                continue
            data, create_only = call_to_interaction(call)
            _, created = upsert_interaction(
                Source.BINOTEL, call_id, data, create_only=create_only, autofill_customer=True
            )
            if created:
                log.created_count += 1
            else:
                log.updated_count += 1
    return log
