from datetime import datetime, timedelta, timezone as dt_tz
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import Workbook

from core.integrations import binotel, jira
from core.integrations.excel_import import import_calls_excel
from core.models import CallStatus, Category, Direction, Interaction, Source, SyncLog
from core.phones import normalize_phone
from core.services import upsert_interaction


class PhoneTests(TestCase):
    def test_normalize(self):
        self.assertEqual(normalize_phone("067 123-45-67"), "380671234567")
        self.assertEqual(normalize_phone("+38 (067) 123 45 67"), "380671234567")
        self.assertEqual(normalize_phone(671234567), "380671234567")
        self.assertEqual(normalize_phone(380671234567.0), "380671234567")
        self.assertEqual(normalize_phone(None), "")


class UpsertTests(TestCase):
    def test_no_duplicates_and_manual_fields_kept(self):
        now = timezone.now()
        obj, created = upsert_interaction(Source.BINOTEL, "1", {"created_at": now, "status": "missed"})
        self.assertTrue(created)
        obj.question = "Як налаштувати?"
        obj.save()
        obj2, created = upsert_interaction(Source.BINOTEL, "1", {"created_at": now, "status": "answered"})
        self.assertFalse(created)
        self.assertEqual(Interaction.objects.count(), 1)
        obj2.refresh_from_db()
        self.assertEqual(obj2.status, "answered")
        self.assertEqual(obj2.question, "Як налаштувати?")

    def test_autofill_customer_by_phone(self):
        Interaction.objects.create(
            source=Source.EXCEL, external_id="x", created_at=timezone.now() - timedelta(days=3),
            customer_phone="380671234567", customer_name="Іван", customer_org="Кафе", customer_position="Адмін",
        )
        obj, _ = upsert_interaction(
            Source.BINOTEL, "2", {"created_at": timezone.now(), "customer_phone": "0671234567"},
            autofill_customer=True,
        )
        self.assertEqual((obj.customer_name, obj.customer_org, obj.customer_position), ("Іван", "Кафе", "Адмін"))


class CountingTests(TestCase):
    def test_countable_excludes_missed_and_outgoing(self):
        now = timezone.now()
        mk = lambda i, **kw: Interaction.objects.create(source=Source.BINOTEL, external_id=str(i), created_at=now, **kw)
        mk(1, status=CallStatus.ANSWERED)
        mk(2, status=CallStatus.MISSED)
        mk(3, status=CallStatus.ANSWERED, direction=Direction.OUTGOING)
        Interaction.objects.create(source=Source.JIRA, external_id="SD-1", created_at=now)
        self.assertEqual(Interaction.objects.countable().count(), 2)
        self.assertEqual(Interaction.objects.missed_calls().count(), 1)
        self.assertEqual(Interaction.objects.calls_without_card().count(), 1)


JIRA_CFG = {"ENABLED": True, "DEPLOYMENT": "cloud", "BASE_URL": "https://x.atlassian.net",
            "EMAIL": "a@b.c", "API_TOKEN": "t", "PROJECTS": ["SD"], "EXTRA_JQL": ""}


def jira_issue(key, summary="Не працює друк"):
    return {"key": key, "fields": {
        "summary": summary, "created": "2026-12-18T10:15:30.000+0200",
        "status": {"name": "Відкрито"}, "reporter": {"displayName": "Клієнт"},
        "assignee": {"displayName": "Олена"}, "project": {"key": "SD"},
        "description": {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Опис"}]}]},
    }}


class FakeClient:
    def __init__(self, items, cfg=JIRA_CFG):
        self.items, self.cfg = items, cfg

    def search(self, jql):
        self.jql = jql
        return iter(self.items)

    def incoming_calls(self, start, end):
        return iter(self.items)


class JiraTests(TestCase):
    def test_sync_twice_no_duplicates(self):
        client = FakeClient([jira_issue("SD-1"), jira_issue("SD-2")])
        log = jira.sync_jira(client)
        self.assertEqual(log.created_count, 2)
        self.assertIn('project in ("SD")', client.jql)
        client2 = FakeClient([jira_issue("SD-1", "Оновлено")])
        log2 = jira.sync_jira(client2)
        self.assertEqual((log2.created_count, log2.updated_count), (0, 1))
        self.assertEqual(Interaction.objects.count(), 2)
        it = Interaction.objects.get(external_id="SD-1")
        self.assertEqual(it.question, "Оновлено")
        self.assertEqual(it.raw_text, "Опис")
        self.assertEqual(it.url, "https://x.atlassian.net/browse/SD-1")
        self.assertEqual(it.created_at, datetime(2026, 12, 18, 8, 15, 30, tzinfo=dt_tz.utc))

    def test_error_logged(self):
        class Broken(FakeClient):
            def search(self, jql):
                raise RuntimeError("401")
        with self.assertRaises(RuntimeError):
            jira.sync_jira(Broken([]))
        self.assertEqual(SyncLog.objects.get().status, SyncLog.Status.ERROR)

    def test_cloud_pagination(self):
        session = mock.Mock()
        session.headers = {}
        pages = [
            {"issues": [jira_issue("SD-1")], "nextPageToken": "abc", "isLast": False},
            {"issues": [jira_issue("SD-2")], "isLast": True},
        ]
        session.get.side_effect = [mock.Mock(json=mock.Mock(return_value=p), raise_for_status=mock.Mock()) for p in pages]
        client = jira.JiraClient(JIRA_CFG, session=session)
        keys = [i["key"] for i in client.search("x")]
        self.assertEqual(keys, ["SD-1", "SD-2"])
        self.assertEqual(session.get.call_args_list[1].kwargs["params"]["nextPageToken"], "abc")


def binotel_call(cid, disposition="ANSWER", billsec=60):
    return {"generalCallID": cid, "startTime": "1766131200", "callType": "0",
            "externalNumber": "0671234567", "disposition": disposition, "billsec": billsec,
            "employeeData": {"name": "Андрій"}, "pbxNumberData": {"number": "0441234567", "name": "Основна"}}


class BinotelTests(TestCase):
    def test_sync_and_rerun(self):
        client = FakeClient([binotel_call("100"), binotel_call("101", "NO ANSWER", 0)])
        binotel.sync_binotel(client)
        binotel.sync_binotel(client)
        self.assertEqual(Interaction.objects.count(), 2)
        self.assertEqual(Interaction.objects.get(external_id="101").status, CallStatus.MISSED)
        self.assertEqual(Interaction.objects.get(external_id="100").customer_phone, "380671234567")
        self.assertEqual(SyncLog.objects.filter(status="success").count(), 2)

    def test_incremental_window(self):
        binotel.sync_binotel(FakeClient([]))
        first = SyncLog.objects.get()
        from core.services import sync_window
        start, _ = sync_window(Source.BINOTEL)
        self.assertLess(start, first.window_end)
        self.assertGreater(start, first.window_end - timedelta(hours=1))


class ExcelImportTests(TestCase):
    def make_file(self, path):
        wb = Workbook()
        ws = wb.active
        ws.append(["Журнал дзвінків"])
        ws.append(["Дата", "Заклад", "Посада", "ПІБ", "Номер телефону", "Менеджер", "Питання", "Категорія", "Коментар"])
        ws.append([datetime(2026, 12, 1, 10, 30), "Кафе", "Адмін", "Іван", "067 123 45 67", "Олена", "Друк", "Налаштування", ""])
        ws.append(["02.12.2026", "Бар", "Власник", "Петро", 671112233, "Андрій", "Оплата", "Оплата", "терміново"])
        ws.append([None, None, None, None, None, None, None, None, None])
        ws.append(["кривий", "Бар", "", "", "", "", "", "", ""])
        wb.save(path)

    def test_import_idempotent(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "calls.xlsx")
            self.make_file(path)
            r1 = import_calls_excel(path)
            r2 = import_calls_excel(path)
        self.assertEqual((r1.created, r1.skipped), (2, 1))
        self.assertEqual((r2.created, r2.updated), (0, 2))
        self.assertEqual(Interaction.objects.count(), 2)
        self.assertEqual(Category.objects.count(), 2)
        it = Interaction.objects.get(customer_name="Іван")
        self.assertEqual(it.customer_phone, "380671234567")
        self.assertEqual(timezone.localtime(it.created_at).hour, 10)


class DashboardTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("u", password="p")
        now = timezone.now()
        Interaction.objects.create(source=Source.JIRA, external_id="SD-1", created_at=now, channel="Jira", chat_id="SD")
        Interaction.objects.create(source=Source.BINOTEL, external_id="1", created_at=now, status="missed")

    def test_login_required(self):
        resp = self.client.get(reverse("dashboard:index"))
        self.assertEqual(resp.status_code, 302)

    @override_settings(STORAGES={"default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
                                 "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}})
    def test_index_and_export(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse("dashboard:index"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["s"]["total"], 1)
        self.assertEqual(resp.context["s"]["missed"], 1)
        resp = self.client.get(reverse("dashboard:export"))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content.startswith(b"PK"))
