"""Tests for the feature contract and the importance-aware verdict.

The feature spec is shared between the training pipeline and the lineage
published to DataHub, so these guard the property that makes the whole claim
credible: the catalog cannot describe features the pipeline does not compute.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.guard import AgentReasoner, ModelGuardian
from ml.features import (
    CATEGORICAL_FEATURES,
    FEATURE_SPECS,
    NUMERIC_FEATURES,
    MissingSourceColumn,
    build_features,
    _email_domain,
    _tenure_days,
)

CUSTOMERS = "urn:li:dataset:(urn:li:dataPlatform:sqlite,fiction-retail.main.customers,PROD)"
LTV_MODEL = "urn:li:mlModel:(urn:li:dataPlatform:mlflow,customer_ltv_model,PROD)"


# --- feature contract ---------------------------------------------------------

def test_every_feature_declares_its_source_column():
    """Lineage is generated from this, so a blank source would publish a lie."""
    for spec in FEATURE_SPECS.values():
        assert spec.source_table and spec.source_column
        assert spec.transform
        assert spec.kind in {"numeric", "categorical"}


def test_feature_groups_cover_every_spec():
    assert set(NUMERIC_FEATURES) | set(CATEGORICAL_FEATURES) == set(FEATURE_SPECS)


def test_dropping_a_source_column_raises_instead_of_imputing():
    """Silently filling in a dropped column is the failure this project exists
    to prevent — the pipeline must stop."""
    import pandas as pd

    frame = pd.DataFrame({
        "signup_date": ["2023-01-01"], "country": ["de"],
        "order_count": [3], "lifetime_spend": [10.0], "avg_basket_value": [5.0],
    })  # no `email`
    with pytest.raises(MissingSourceColumn, match="email"):
        build_features(frame)


def test_build_features_applies_the_declared_transforms():
    import pandas as pd

    frame = pd.DataFrame({
        "email": ["a@Example.COM"], "signup_date": ["2023-12-01"], "country": ["de"],
        "order_count": [3], "lifetime_spend": [10.0], "avg_basket_value": [5.0],
    })
    out = build_features(frame)
    assert out["email_domain"].iloc[0] == "example.com"
    assert out["home_country"].iloc[0] == "DE"
    assert out["tenure_days"].iloc[0] == 30.0
    assert list(out.columns) == list(FEATURE_SPECS)


@pytest.mark.parametrize("value,expected", [
    ("user@example.com", "example.com"),
    ("weird@sub.example.co.uk", "sub.example.co.uk"),
    ("no-at-sign", "unknown"),
    (None, "unknown"),
])
def test_email_domain_handles_malformed_input(value, expected):
    assert _email_domain(value) == expected


def test_tenure_days_survives_unparseable_dates():
    assert _tenure_days("not-a-date") == 0.0
    assert _tenure_days(None) == 0.0


# --- importance-aware verdict -------------------------------------------------

class Metric:
    def __init__(self, name, value):
        self.name = name
        self.value = value


class ModelPropsGraph:
    def __init__(self, metrics):
        self.metrics = metrics

    def get_aspect(self, entity_urn, aspect_type):
        if aspect_type.__name__ != "MLModelPropertiesClass":
            return None

        class _P:
            trainingMetrics = self.metrics

        return _P()


def _guardian(metrics):
    return ModelGuardian(graph=ModelPropsGraph(metrics), emitter=object())


def test_measured_importance_is_attached_to_the_destroyed_feature():
    features = [{"feature": "email_domain", "source_column": "email", "transform": "x"}]
    _guardian([Metric("importance/email_domain", "-0.0018"),
               Metric("mae", "2054.31")]).annotate_feature_importance(features, [LTV_MODEL])
    assert features[0]["importance"] == pytest.approx(-0.0018)


def test_unmeasured_feature_is_left_unknown_not_assumed_harmless():
    features = [{"feature": "tenure_days", "source_column": "signup_date", "transform": "x"}]
    _guardian([Metric("importance/email_domain", "0.1")]).annotate_feature_importance(
        features, [LTV_MODEL]
    )
    assert "importance" not in features[0]


def test_unparseable_metric_values_are_skipped():
    features = [{"feature": "email_domain", "source_column": "email", "transform": "x"}]
    _guardian([Metric("importance/email_domain", "n/a")]).annotate_feature_importance(
        features, [LTV_MODEL]
    )
    assert "importance" not in features[0]


def test_report_says_a_worthless_feature_still_breaks_the_job():
    features = [{"source_column": "email", "feature": "email_domain",
                 "transform": "SPLIT(email,'@')[1]", "importance": -0.0018}]
    out = AgentReasoner.analyze_impact(
        None, CUSTOMERS, ["email"], [LTV_MODEL], [LTV_MODEL], features
    )
    report = out["ai_report"]
    assert "would not suffer" in report
    assert "fail outright" in report


def test_report_calls_out_a_load_bearing_feature():
    features = [{"source_column": "signup_date", "feature": "tenure_days",
                 "transform": "DATEDIFF(...)", "importance": 0.4428}]
    out = AgentReasoner.analyze_impact(
        None, CUSTOMERS, ["signup_date"], [LTV_MODEL], [LTV_MODEL], features
    )
    assert "load-bearing" in out["ai_report"]
    assert "degrades predictions" in out["ai_report"]
