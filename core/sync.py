import logging

from django.conf import settings

from .integrations.binotel import sync_binotel
from .integrations.jira import sync_jira

logger = logging.getLogger(__name__)

SYNCERS = {
    "jira": (lambda: settings.JIRA["ENABLED"], sync_jira),
    "binotel": (lambda: settings.BINOTEL["ENABLED"], sync_binotel),
}


def run_all(only=None):
    """Запускає увімкнені джерела. Помилка одного джерела не зупиняє інші."""
    results = {}
    for name, (enabled, func) in SYNCERS.items():
        if only and name not in only:
            continue
        if not only and not enabled():
            continue
        try:
            results[name] = func()
        except Exception as exc:
            results[name] = exc
    return results
