"""API-level tests for the webhook contract.

The guardian is replaced with a stub, so these assert the HTTP behaviour a CI/CD
pipeline would depend on — in particular that an unreachable graph is an error
and never a quiet approval.
"""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend import app as app_module
from backend.guard import LineageUnavailable

CUSTOMERS = "urn:li:dataset:(urn:li:dataPlatform:sqlite,fiction-retail.main.customers,PROD)"
LTV_MODEL = "urn:li:mlModel:(urn:li:dataPlatform:mlflow,customer_ltv_model,PROD)"

DROP_EMAIL = {
    "dataset_urn": CUSTOMERS,
    "old_fields": [{"name": "id", "type": "VARCHAR"}, {"name": "email", "type": "VARCHAR"}],
    "new_fields": [{"name": "id", "type": "VARCHAR"}],
    "actor": "dataeng-alice",
}


class StubGuardian:
    def __init__(self, depths=None, fail=False, features=None):
        self.depths = depths if depths is not None else {LTV_MODEL: 2}
        self.fail = fail
        self.features = features or []
        self.blocked = False
        self.direct_passed = None

    def walk_downstream(self, dataset_urn):
        if self.fail:
            raise LineageUnavailable("connection refused")
        return dict(self.depths)

    def direct_ml_models(self, depths):
        return [u for u, d in depths.items() if d <= 2]

    def resolve_impacted_features(self, dataset_urn, removed_columns, downstream):
        return self.features

    def models_trained_on_features(self, impacted_features):
        return [f["model"] for f in impacted_features if "model" in f]

    def assess_impact(self, old_fields, new_fields, models):
        old = {f["name"] for f in old_fields}
        new = {f["name"] for f in new_fields}
        missing = sorted(old - new)
        return ([f"CRITICAL: {c} removed" for c in missing], missing)

    def block_change(self, dataset_urn, violations, models, missing, direct=None, features=None):
        self.blocked = True
        self.direct_passed = direct
        return {
            "status": "BLOCKED",
            "dataset": dataset_urn,
            "violations": violations,
            "impacted_features": features or [],
        }


@pytest.fixture
def client(monkeypatch):
    def install(guardian):
        monkeypatch.setattr(app_module, "get_guardian", lambda: guardian)
        return TestClient(app_module.app, raise_server_exceptions=False)

    return install


def test_breaking_change_is_blocked(client):
    c = client(StubGuardian())
    r = c.post("/webhook/schema-change", json=DROP_EMAIL)
    assert r.status_code == 200
    assert r.json()["status"] == "BLOCKED"


def test_unreachable_graph_returns_503_not_allowed(client):
    c = client(StubGuardian(fail=True))
    r = c.post("/webhook/schema-change", json=DROP_EMAIL)
    assert r.status_code == 503
    assert "ALLOWED" not in r.text


def test_no_downstream_models_is_allowed(client):
    c = client(StubGuardian(depths={}))
    r = c.post("/webhook/schema-change", json=DROP_EMAIL)
    assert r.json()["status"] == "ALLOWED"


def test_non_breaking_change_is_allowed(client):
    c = client(StubGuardian())
    payload = dict(DROP_EMAIL, new_fields=DROP_EMAIL["old_fields"])
    r = c.post("/webhook/schema-change", json=payload)
    assert r.json()["status"] == "ALLOWED"


def test_column_level_evidence_overrides_hop_distance(client):
    """A model four hops out via a feature table is still confirmed affected if
    fine-grained lineage links it to the dropped column."""
    guardian = StubGuardian(
        depths={LTV_MODEL: 4},
        features=[{
            "source_column": "email",
            "feature": "email_domain",
            "feature_dataset_urn": "urn:li:dataset:(urn:li:dataPlatform:feast,f,PROD)",
            "transform": "SPLIT(email,'@')[1]",
            "model": LTV_MODEL,
        }],
    )
    c = client(guardian)
    r = c.post("/webhook/schema-change", json=DROP_EMAIL)
    assert r.json()["status"] == "BLOCKED"
    assert guardian.direct_passed == [LTV_MODEL]


def test_unlisted_script_is_rejected(client):
    c = client(StubGuardian())
    r = c.post("/api/run-script", json={"script_name": "rm", "args": ["-rf", "/"]})
    assert r.status_code == 400
