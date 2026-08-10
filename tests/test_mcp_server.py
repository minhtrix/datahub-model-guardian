"""Tests for the MCP tool surface.

The guardian is stubbed, so these assert the contract an MCP client sees:
tool registration, JSON shapes, and that failures come back as actionable
messages rather than exceptions or a misleading "safe".
"""

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend import mcp_server
from backend.guard import LineageUnavailable

CUSTOMERS = "urn:li:dataset:(urn:li:dataPlatform:sqlite,fiction-retail.main.customers,PROD)"
LTV_MODEL = "urn:li:mlModel:(urn:li:dataPlatform:mlflow,customer_ltv_model,PROD)"

BLOCKED = {
    "status": "BLOCKED",
    "dataset": CUSTOMERS,
    "violations": ["CRITICAL: Column 'email' was removed"],
    "missing_columns": ["email"],
    "impacted_models": [LTV_MODEL],
    "impacted_model_names": ["customer_ltv_model"],
    "direct_models": [LTV_MODEL],
    "direct_model_names": ["customer_ltv_model"],
    "impacted_features": [
        {"source_column": "email", "feature": "email_domain",
         "feature_dataset": "f", "transform": "SPLIT(email,'@')[1]"}
    ],
    "agent": {
        "ai_report": "report text",
        "fix_suggestion": "deprecate first",
        "sql_patch": "ALTER TABLE customers ...",
        "field_terms_by_column": {"email": ["PII"]},
    },
}


class StubField:
    def __init__(self, name, native="VARCHAR"):
        self.fieldPath = name
        self.nativeDataType = native


class StubSchema:
    def __init__(self, names):
        self.fields = [StubField(n) for n in names]


class StubGraph:
    def __init__(self, schema_names=("customer_id", "email"), fail=False):
        self.schema_names = schema_names
        self.fail = fail

    def get_aspect(self, entity_urn, aspect_type):
        if self.fail:
            raise RuntimeError("connection refused")
        return StubSchema(self.schema_names) if self.schema_names else None


class StubGuardian:
    def __init__(self, verdict=None, graph=None, depths=None, fail=False):
        self.verdict = verdict or BLOCKED
        self.graph = graph or StubGraph()
        self.depths = depths if depths is not None else {LTV_MODEL: 3}
        self.fail = fail

    def evaluate_schema_change(self, dataset_urn, old_fields, new_fields):
        if self.fail:
            raise LineageUnavailable("connection refused")
        return self.verdict

    def trace_ml_models_with_depth(self, dataset_urn):
        if self.fail:
            raise LineageUnavailable("connection refused")
        return self.depths


@pytest.fixture
def use_guardian(monkeypatch):
    def install(guardian):
        monkeypatch.setattr(mcp_server, "_get_guardian", lambda: guardian)
    return install


def call(name, args):
    result = asyncio.run(mcp_server.mcp.call_tool(name, args))
    return json.loads(result.content[0].text)


def test_all_tools_are_registered_and_read_only():
    tools = asyncio.run(mcp_server.mcp.list_tools())
    names = {t.name for t in tools}
    assert names == {
        "guardian_check_schema_change",
        "guardian_check_column_drop",
        "guardian_list_downstream_models",
    }
    # Nothing here writes to DataHub; an agent must be able to trust that.
    assert all(t.annotations.read_only_hint for t in tools)


def test_check_schema_change_reports_features_and_models(use_guardian):
    use_guardian(StubGuardian())
    out = call("guardian_check_schema_change", {"params": {
        "dataset_urn": CUSTOMERS,
        "old_fields": [{"name": "customer_id", "type": "VARCHAR"},
                       {"name": "email", "type": "VARCHAR"}],
        "new_fields": [{"name": "customer_id", "type": "VARCHAR"}],
    }})
    assert out["verdict"] == "BLOCKED"
    assert out["confirmed_models"] == ["customer_ltv_model"]
    assert out["destroyed_features"][0]["feature"] == "email_domain"
    assert out["glossary_terms_on_removed_columns"] == {"email": ["PII"]}


def test_allowed_verdict_is_compact(use_guardian):
    use_guardian(StubGuardian(verdict={
        "status": "ALLOWED", "dataset": CUSTOMERS, "reason": "No downstream ML models found."
    }))
    out = call("guardian_check_schema_change", {"params": {
        "dataset_urn": CUSTOMERS,
        "old_fields": [{"name": "customer_id", "type": "VARCHAR"}],
        "new_fields": [{"name": "customer_id", "type": "VARCHAR"}],
    }})
    assert out["verdict"] == "ALLOWED"
    assert "destroyed_features" not in out


def test_unreachable_graph_is_reported_as_unknown_not_safe(use_guardian):
    use_guardian(StubGuardian(fail=True))
    out = call("guardian_check_schema_change", {"params": {
        "dataset_urn": CUSTOMERS,
        "old_fields": [{"name": "email", "type": "VARCHAR"}],
        "new_fields": [],
    }})
    assert "error" in out
    assert "ALLOWED" not in json.dumps(out)
    assert "not 'safe'" in out["suggestion"]


def test_column_drop_rejects_a_column_that_does_not_exist(use_guardian):
    use_guardian(StubGuardian(graph=StubGraph(schema_names=("customer_id", "email"))))
    out = call("guardian_check_column_drop", {"params": {
        "dataset_urn": CUSTOMERS, "columns": ["nope"],
    }})
    assert "error" in out
    # The suggestion must let the agent recover without another round trip.
    assert "customer_id" in out["suggestion"] and "email" in out["suggestion"]


def test_column_drop_explains_a_missing_schema(use_guardian):
    use_guardian(StubGuardian(graph=StubGraph(schema_names=())))
    out = call("guardian_check_column_drop", {"params": {
        "dataset_urn": CUSTOMERS, "columns": ["email"],
    }})
    assert "No schema found" in out["error"]


def test_list_downstream_models_reports_hops(use_guardian):
    use_guardian(StubGuardian())
    out = call("guardian_list_downstream_models", {"params": {"dataset_urn": CUSTOMERS}})
    assert out["count"] == 1
    assert out["models"][0] == {
        "name": "customer_ltv_model", "urn": LTV_MODEL, "hops": 3
    }


def test_no_downstream_models_is_an_empty_list_not_an_error(use_guardian):
    use_guardian(StubGuardian(depths={}))
    out = call("guardian_list_downstream_models", {"params": {"dataset_urn": CUSTOMERS}})
    assert out["count"] == 0 and out["models"] == []
