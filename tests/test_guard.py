"""Tests for the Model Guardian decision logic.

These run without DataHub: the lineage graph and the emitter are faked, so the
suite covers the reasoning rather than the transport. Every case here maps to a
defect that shipped in the first version.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.guard import (
    AgentReasoner,
    LineageUnavailable,
    ModelGuardian,
    schema_guard_assertion_urn,
)

CUSTOMERS = "urn:li:dataset:(urn:li:dataPlatform:sqlite,fiction-retail.main.customers,PROD)"
ORDERS = "urn:li:dataset:(urn:li:dataPlatform:sqlite,fiction-retail.main.orders,PROD)"
LTV_JOB = "urn:li:dataJob:(urn:li:dataFlow:(airflow,ml_training_pipeline,PROD),train_customer_ltv_model)"
FORECAST_JOB = "urn:li:dataJob:(urn:li:dataFlow:(airflow,ml_training_pipeline,PROD),train_demand_forecast_model)"
LTV_MODEL = "urn:li:mlModel:(urn:li:dataPlatform:mlflow,customer_ltv_model,PROD)"
FORECAST_MODEL = "urn:li:mlModel:(urn:li:dataPlatform:mlflow,demand_forecast_model,PROD)"


class FakeRel:
    def __init__(self, downstream_urn):
        self.downstream_urn = downstream_urn


class FakeResult:
    def __init__(self, urns):
        self.relationships = [FakeRel(u) for u in urns]


class FakeGraph:
    """Serves a canned downstream adjacency map.

    customers -> ltv training job   -> customer_ltv_model      (2 hops, direct)
    customers -> orders -> forecast job -> demand_forecast_model (3 hops, indirect)
    """

    def __init__(self, edges=None, fail=False):
        self.fail = fail
        self.edges = edges if edges is not None else {
            CUSTOMERS: [LTV_JOB, ORDERS],
            LTV_JOB: [LTV_MODEL],
            ORDERS: [FORECAST_JOB],
            FORECAST_JOB: [FORECAST_MODEL],
        }

    def scroll_lineage(self, urns, direction, count):
        if self.fail:
            raise RuntimeError("connection refused")
        out = []
        for u in urns:
            out.extend(self.edges.get(u, []))
        return FakeResult(out)


def make_guardian(**kw):
    return ModelGuardian(graph=FakeGraph(**kw), emitter=object())


# --- lineage traversal -------------------------------------------------------

def test_traversal_reaches_models_through_the_training_job():
    """A model is two hops away, so a single-hop lookup would find nothing."""
    depths = make_guardian().trace_ml_models_with_depth(CUSTOMERS)
    assert depths[LTV_MODEL] == 2
    assert depths[FORECAST_MODEL] == 3


def test_direct_and_indirect_models_are_distinguished():
    g = make_guardian()
    depths = g.trace_ml_models_with_depth(CUSTOMERS)
    assert g.direct_ml_models(depths) == [LTV_MODEL]


def test_no_downstream_models_returns_empty_not_a_guess():
    """The old code invented a model here, which turned every drop into a block."""
    g = ModelGuardian(graph=FakeGraph(edges={}), emitter=object())
    assert g.trace_ml_models_with_depth(CUSTOMERS) == {}


def test_unreachable_graph_raises_rather_than_reporting_safe():
    with pytest.raises(LineageUnavailable):
        make_guardian(fail=True).trace_ml_models_with_depth(CUSTOMERS)


def test_traversal_terminates_on_a_lineage_cycle():
    cyclic = {CUSTOMERS: [ORDERS], ORDERS: [CUSTOMERS]}
    g = ModelGuardian(graph=FakeGraph(edges=cyclic), emitter=object())
    assert g.trace_ml_models_with_depth(CUSTOMERS) == {}


# --- schema diff -------------------------------------------------------------

def test_dropped_column_is_a_violation():
    g = make_guardian()
    violations, missing = g.assess_impact(
        [{"name": "id", "type": "VARCHAR"}, {"name": "email", "type": "VARCHAR"}],
        [{"name": "id", "type": "VARCHAR"}],
        [LTV_MODEL],
    )
    assert missing == ["email"]
    assert len(violations) == 1


def test_type_change_is_a_violation():
    g = make_guardian()
    violations, missing = g.assess_impact(
        [{"name": "id", "type": "VARCHAR"}],
        [{"name": "id", "type": "INT"}],
        [LTV_MODEL],
    )
    assert missing == []
    assert "changed type" in violations[0]


def test_added_column_is_not_a_violation():
    g = make_guardian()
    violations, missing = g.assess_impact(
        [{"name": "id", "type": "VARCHAR"}],
        [{"name": "id", "type": "VARCHAR"}, {"name": "tier", "type": "VARCHAR"}],
        [LTV_MODEL],
    )
    assert violations == []
    assert missing == []


# --- agent report ------------------------------------------------------------

class FakeTerm:
    def __init__(self, urn):
        self.urn = urn


class FakeTerms:
    def __init__(self, urns):
        self.terms = [FakeTerm(u) for u in urns]


class FakeFieldInfo:
    def __init__(self, field_path, term_urns):
        self.fieldPath = field_path
        self.glossaryTerms = FakeTerms(term_urns)


class FakeSchemaMetadata:
    def __init__(self, fields):
        self.editableSchemaFieldInfo = fields


class TermGraph:
    """Returns dataset-level terms and field-level terms separately."""

    def __init__(self, dataset_terms=(), field_terms=None):
        self.dataset_terms = dataset_terms
        self.field_terms = field_terms or {}

    def get_aspect(self, entity_urn, aspect_type):
        name = aspect_type.__name__
        if name == "GlossaryTermsClass":
            return FakeTerms(self.dataset_terms) if self.dataset_terms else None
        if name == "EditableSchemaMetadataClass":
            if not self.field_terms:
                return None
            return FakeSchemaMetadata(
                [FakeFieldInfo(c, t) for c, t in self.field_terms.items()]
            )
        return None


def test_pii_on_the_removed_column_drives_the_governance_finding():
    graph = TermGraph(field_terms={"email": ["urn:li:glossaryTerm:PII"]})
    out = AgentReasoner.analyze_impact(graph, CUSTOMERS, ["email"], [LTV_MODEL], [LTV_MODEL])
    assert out["glossary_terms"] == ["PII"]
    assert "classified PII" in out["ai_report"]


def test_table_level_terms_are_not_attributed_to_the_column():
    """A term on the table said nothing about the dropped column, but the
    report used to claim it did."""
    graph = TermGraph(dataset_terms=["urn:li:glossaryTerm:customer_segment"])
    out = AgentReasoner.analyze_impact(graph, CUSTOMERS, ["email"], [LTV_MODEL], [LTV_MODEL])
    assert out["glossary_terms"] == []
    assert out["dataset_terms"] == ["customer_segment"]
    assert "No glossary terms are attached" in out["ai_report"]
    assert "classified PII" not in out["ai_report"]


def test_indirect_models_are_flagged_as_lower_confidence():
    graph = TermGraph()
    out = AgentReasoner.analyze_impact(
        graph, CUSTOMERS, ["email"], [LTV_MODEL, FORECAST_MODEL], [LTV_MODEL]
    )
    assert "Models training directly on this table: customer_ltv_model" in out["ai_report"]
    assert "demand_forecast_model (lower confidence" in out["ai_report"]


def test_sql_patch_uses_the_table_name_not_the_urn_path():
    """`ALTER TABLE fiction-retail.main.customers` is not runnable SQL."""
    out = AgentReasoner.analyze_impact(TermGraph(), CUSTOMERS, ["email"], [LTV_MODEL], [LTV_MODEL])
    assert "ALTER TABLE customers" in out["sql_patch"]
    assert "fiction-retail" not in out["sql_patch"]


# --- end-to-end verdict -------------------------------------------------------

class FullGraph(FakeGraph):
    """Lineage plus the aspects analyze_impact and feature resolution read."""

    def __init__(self, fine_grained=None, **kw):
        super().__init__(**kw)
        self.fine_grained = fine_grained or []

    def get_aspect(self, entity_urn, aspect_type):
        name = aspect_type.__name__
        if name == "UpstreamLineageClass" and entity_urn == FEATURES:
            class _A:
                fineGrainedLineages = self.fine_grained
            return _A()
        return None


FEATURES = "urn:li:dataset:(urn:li:dataPlatform:feast,fiction-retail.customer_ltv_features,PROD)"


class FineGrained:
    def __init__(self, upstreams, downstreams, transform):
        self.upstreams = upstreams
        self.downstreams = downstreams
        self.transformOperation = transform


def _guardian_with_features():
    import datahub.emitter.mce_builder as b

    edges = {
        CUSTOMERS: [FEATURES],
        FEATURES: [LTV_JOB],
        LTV_JOB: [LTV_MODEL],
    }
    fg = [FineGrained(
        [b.make_schema_field_urn(CUSTOMERS, "email")],
        [b.make_schema_field_urn(FEATURES, "email_domain")],
        "SPLIT(email,'@')[1]",
    )]
    graph = FullGraph(fine_grained=fg, edges=edges)
    return ModelGuardian(graph=graph, emitter=RecordingEmitter())


def test_dropping_a_feature_source_column_blocks_and_names_the_feature():
    g = _guardian_with_features()
    report = g.evaluate_schema_change(
        CUSTOMERS,
        [{"name": "id", "type": "VARCHAR"}, {"name": "email", "type": "VARCHAR"}],
        [{"name": "id", "type": "VARCHAR"}],
    )
    assert report["status"] == "BLOCKED"
    assert report["impacted_features"][0]["feature"] == "email_domain"
    # Confirmed by column-level evidence even though the model is 3 hops away.
    assert report["direct_model_names"] == ["customer_ltv_model"]


def test_dropping_an_unused_column_still_blocks_but_names_no_feature():
    g = _guardian_with_features()
    report = g.evaluate_schema_change(
        CUSTOMERS,
        [{"name": "id", "type": "VARCHAR"}, {"name": "phone", "type": "VARCHAR"}],
        [{"name": "id", "type": "VARCHAR"}],
    )
    assert report["status"] == "BLOCKED"
    assert report["impacted_features"] == []
    assert "could not be established" in report["agent"]["ai_report"]


def test_retyping_a_column_also_reports_the_feature_it_breaks():
    """SPLIT(email,'@') does not survive email becoming an INT. Looking only at
    dropped columns missed exactly the changes that corrupt a model quietly."""
    g = _guardian_with_features()
    report = g.evaluate_schema_change(
        CUSTOMERS,
        [{"name": "id", "type": "VARCHAR"}, {"name": "email", "type": "VARCHAR"}],
        [{"name": "id", "type": "VARCHAR"}, {"name": "email", "type": "INT"}],
    )
    assert report["status"] == "BLOCKED"
    assert report["impacted_features"][0]["feature"] == "email_domain"
    assert "changed type" in report["violations"][0]


def test_non_breaking_change_is_allowed_end_to_end():
    g = _guardian_with_features()
    report = g.evaluate_schema_change(
        CUSTOMERS,
        [{"name": "id", "type": "VARCHAR"}],
        [{"name": "id", "type": "VARCHAR"}, {"name": "tier", "type": "VARCHAR"}],
    )
    assert report["status"] == "ALLOWED"


def test_table_with_no_models_is_allowed_end_to_end():
    g = ModelGuardian(graph=FullGraph(edges={}), emitter=RecordingEmitter())
    report = g.evaluate_schema_change(
        CUSTOMERS,
        [{"name": "id", "type": "VARCHAR"}, {"name": "email", "type": "VARCHAR"}],
        [{"name": "id", "type": "VARCHAR"}],
    )
    assert report["status"] == "ALLOWED"
    assert "No downstream ML models" in report["reason"]


# --- write-back ---------------------------------------------------------------

class RecordingEmitter:
    def __init__(self):
        self.emitted = []

    def emit(self, mcp):
        self.emitted.append(mcp)


class TagGraph:
    def __init__(self, tags):
        self._tags = tags

    def get_aspect(self, entity_urn, aspect_type):
        from datahub.metadata.schema_classes import GlobalTagsClass, TagAssociationClass

        if aspect_type.__name__ != "GlobalTagsClass":
            return None
        return GlobalTagsClass(tags=[TagAssociationClass(tag=t) for t in self._tags])


def test_blocking_preserves_existing_tags():
    """globalTags is replace-style: writing MLGuardBlocked on its own deleted
    the pii classification the guard is supposed to defend."""
    from backend.guard import merge_tags

    g = ModelGuardian(graph=TagGraph(["urn:li:tag:pii"]), emitter=RecordingEmitter())
    merged = merge_tags(g, CUSTOMERS, add=["urn:li:tag:MLGuardBlocked"])
    assert merged == ["urn:li:tag:pii", "urn:li:tag:MLGuardBlocked"]


def test_approval_swaps_the_block_tag_and_keeps_the_rest():
    from backend.guard import merge_tags

    g = ModelGuardian(
        graph=TagGraph(["urn:li:tag:pii", "urn:li:tag:MLGuardBlocked"]),
        emitter=RecordingEmitter(),
    )
    merged = merge_tags(
        g, CUSTOMERS,
        add=["urn:li:tag:MLGuardApproved"],
        remove=["urn:li:tag:MLGuardBlocked"],
    )
    assert merged == ["urn:li:tag:pii", "urn:li:tag:MLGuardApproved"]


def test_merge_tags_is_idempotent():
    from backend.guard import merge_tags

    g = ModelGuardian(graph=TagGraph(["urn:li:tag:MLGuardBlocked"]), emitter=RecordingEmitter())
    assert merge_tags(g, CUSTOMERS, add=["urn:li:tag:MLGuardBlocked"]) == [
        "urn:li:tag:MLGuardBlocked"
    ]



def test_assertion_urn_is_legal_and_stable():
    """Embedding the dataset URN produced an id with reserved characters, so
    GMS accepted the write but the assertion was never addressable."""
    from datahub.metadata.urns import AssertionUrn

    urn = schema_guard_assertion_urn(CUSTOMERS)
    AssertionUrn.from_string(urn)  # raises if the id is malformed
    assert urn == schema_guard_assertion_urn(CUSTOMERS)
    assert urn != schema_guard_assertion_urn(ORDERS)


def test_report_survives_a_metadata_lookup_failure():
    class BrokenGraph:
        def get_aspect(self, entity_urn, aspect_type):
            raise RuntimeError("aspect service down")

    out = AgentReasoner.analyze_impact(BrokenGraph(), CUSTOMERS, ["email"], [LTV_MODEL], [LTV_MODEL])
    assert out["glossary_terms"] == []
    assert "email" in out["ai_report"]
