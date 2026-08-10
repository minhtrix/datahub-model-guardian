"""API-level tests for the webhook contract.

The decision logic itself is covered in test_guard.py; these assert what the
HTTP layer does with a verdict — in particular that an unreachable graph is an
error and never a quiet approval, and that only a block is written back.
"""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend import app as app_module
from backend.guard import LineageUnavailable

CUSTOMERS = "urn:li:dataset:(urn:li:dataPlatform:sqlite,fiction-retail.main.customers,PROD)"

DROP_EMAIL = {
    "dataset_urn": CUSTOMERS,
    "old_fields": [{"name": "id", "type": "VARCHAR"}, {"name": "email", "type": "VARCHAR"}],
    "new_fields": [{"name": "id", "type": "VARCHAR"}],
    "actor": "dataeng-alice",
}


class StubGuardian:
    def __init__(self, verdict=None, fail=False):
        self.verdict = verdict or {"status": "BLOCKED", "dataset": CUSTOMERS, "violations": ["x"]}
        self.fail = fail
        self.recorded = None

    def evaluate_schema_change(self, dataset_urn, old_fields, new_fields):
        if self.fail:
            raise LineageUnavailable("connection refused")
        return self.verdict

    def record_block(self, report):
        self.recorded = report
        return {**report, "assertion": "urn:li:assertion:stub"}


@pytest.fixture
def client(monkeypatch):
    def install(guardian):
        monkeypatch.setattr(app_module, "get_guardian", lambda: guardian)
        return TestClient(app_module.app, raise_server_exceptions=False)

    return install


def test_breaking_change_is_blocked_and_recorded(client):
    g = StubGuardian()
    r = client(g).post("/webhook/schema-change", json=DROP_EMAIL)
    assert r.status_code == 200
    assert r.json()["status"] == "BLOCKED"
    assert g.recorded is not None, "a block must be written back to DataHub"


def test_unreachable_graph_returns_503_not_allowed(client):
    r = client(StubGuardian(fail=True)).post("/webhook/schema-change", json=DROP_EMAIL)
    assert r.status_code == 503
    assert "ALLOWED" not in r.text


def test_allowed_change_is_not_written_back(client):
    """Nothing should be stamped on a dataset the guard did not block."""
    g = StubGuardian(verdict={"status": "ALLOWED", "dataset": CUSTOMERS, "reason": "no models"})
    r = client(g).post("/webhook/schema-change", json=DROP_EMAIL)
    assert r.json()["status"] == "ALLOWED"
    assert g.recorded is None


def test_unlisted_script_is_rejected(client):
    r = client(StubGuardian()).post("/api/run-script", json={"script_name": "rm", "args": ["-rf", "/"]})
    assert r.status_code == 400
