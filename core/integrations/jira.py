"""Jira Service Management: інкрементальне опитування через REST API.

Cloud:       GET /rest/api/3/search/jql (пагінація nextPageToken), Basic auth email + API token.
Data Center: GET /rest/api/2/search      (пагінація startAt),       Bearer Personal Access Token.
"""
import logging
import math
from datetime import datetime

from django.conf import settings
from django.utils import timezone

from core.models import Source
from core.services import http_session, sync_run, sync_window, upsert_interaction

logger = logging.getLogger(__name__)

FIELDS = "summary,created,updated,status,reporter,assignee,issuetype,project,description"
PAGE_SIZE = 100


class JiraConfigError(RuntimeError):
    pass


def parse_jira_datetime(value: str) -> datetime:
    # Формат Jira: 2026-12-19T10:15:30.000+0200
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%f%z")


def adf_to_text(node) -> str:
    """Перетворює Atlassian Document Format (Cloud, API v3) на простий текст."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(adf_to_text(n) for n in node)
    text = node.get("text", "")
    children = adf_to_text(node.get("content"))
    block = node.get("type") in {"paragraph", "heading", "listItem", "codeBlock", "blockquote"}
    hard_break = node.get("type") == "hardBreak"
    return text + children + ("\n" if block or hard_break else "")


def build_jql(projects, minutes_back: int, extra: str = "") -> str:
    # Відносний час (-Nm) не залежить від часового поясу користувача Jira.
    parts = []
    if projects:
        keys = ", ".join(f'"{p}"' for p in projects)
        parts.append(f"project in ({keys})")
    parts.append(f"updated >= -{max(minutes_back, 1)}m")
    if extra:
        parts.append(f"({extra})")
    return " AND ".join(parts) + " ORDER BY updated ASC"


class JiraClient:
    def __init__(self, cfg=None, session=None):
        self.cfg = cfg or settings.JIRA
        if not self.cfg["BASE_URL"] or not self.cfg["API_TOKEN"]:
            raise JiraConfigError("Не задано JIRA_BASE_URL або JIRA_API_TOKEN")
        self.cloud = self.cfg["DEPLOYMENT"] != "datacenter"
        if self.cloud and not self.cfg["EMAIL"]:
            raise JiraConfigError("Для Jira Cloud потрібен JIRA_EMAIL")
        self.session = session or http_session()
        self.session.headers["Accept"] = "application/json"
        if self.cloud:
            self.session.auth = (self.cfg["EMAIL"], self.cfg["API_TOKEN"])
        else:
            self.session.headers["Authorization"] = f"Bearer {self.cfg['API_TOKEN']}"

    def _get(self, path, params):
        resp = self.session.get(f"{self.cfg['BASE_URL']}{path}", params=params, timeout=60)
        resp.raise_for_status()
        return resp.json()

    def search(self, jql: str):
        """Генератор задач за JQL з урахуванням пагінації."""
        if self.cloud:
            token = None
            while True:
                params = {"jql": jql, "fields": FIELDS, "maxResults": PAGE_SIZE}
                if token:
                    params["nextPageToken"] = token
                data = self._get("/rest/api/3/search/jql", params)
                yield from data.get("issues", [])
                token = data.get("nextPageToken")
                if data.get("isLast", True) or not token:
                    break
        else:
            start = 0
            while True:
                params = {"jql": jql, "fields": FIELDS, "maxResults": PAGE_SIZE, "startAt": start}
                data = self._get("/rest/api/2/search", params)
                issues = data.get("issues", [])
                yield from issues
                start += len(issues)
                if not issues or start >= data.get("total", 0):
                    break


def issue_to_interaction(issue: dict, base_url: str) -> dict:
    f = issue.get("fields", {})
    reporter = f.get("reporter") or {}
    assignee = f.get("assignee") or {}
    project = f.get("project") or {}
    description = f.get("description")
    raw_text = adf_to_text(description) if isinstance(description, (dict, list)) else (description or "")
    return {
        "channel": "Jira Service Management",
        "chat_id": project.get("key", ""),
        "created_at": parse_jira_datetime(f["created"]),
        "customer_name": reporter.get("displayName", ""),
        "manager": assignee.get("displayName", ""),
        "question": f.get("summary", "") or "",
        "status": (f.get("status") or {}).get("name", ""),
        "url": f"{base_url}/browse/{issue['key']}",
        "raw_text": raw_text.strip(),
    }


def sync_jira(client=None):
    start, end = sync_window(Source.JIRA)
    minutes_back = math.ceil((timezone.now() - start).total_seconds() / 60)
    with sync_run(Source.JIRA, start, end) as log:
        client = client or JiraClient()
        jql = build_jql(client.cfg["PROJECTS"], minutes_back, client.cfg["EXTRA_JQL"])
        logger.info("Jira JQL: %s", jql)
        for issue in client.search(jql):
            data = issue_to_interaction(issue, client.cfg["BASE_URL"])
            _, created = upsert_interaction(Source.JIRA, issue["key"], data)
            if created:
                log.created_count += 1
            else:
                log.updated_count += 1
    return log
