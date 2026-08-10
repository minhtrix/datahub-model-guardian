import hashlib
import logging
import time
from typing import List, Dict, Any, Optional
from datahub.ingestion.graph.client import DataHubGraph, DataHubGraphConfig
from datahub.ingestion.graph.openapi import LineageDirection
from datahub.emitter.mcp import MetadataChangeProposalWrapper
from datahub.emitter.rest_emitter import DataHubRestEmitter
from datahub.metadata.schema_classes import (
    TagAssociationClass,
    GlobalTagsClass,
    AssertionInfoClass,
    AssertionTypeClass,
    AssertionStdParameterClass,
    AssertionStdParametersClass,
    AssertionResultClass,
    AssertionResultTypeClass,
    AssertionRunEventClass,
    AssertionRunStatusClass,
    AuditStampClass,
    UpstreamLineageClass,
)
import datahub.emitter.mce_builder as builder

log = logging.getLogger(__name__)


class LineageUnavailable(RuntimeError):
    """Raised when DataHub cannot be reached or the lineage query fails.

    The guard refuses to decide on a broken graph rather than guessing.
    """


class ModelGuardian:
    def __init__(self, gms_server: str = "http://localhost:8080", graph=None, emitter=None):
        # graph/emitter are injectable so the decision logic can be tested
        # without a live DataHub instance.
        self.graph = graph if graph is not None else DataHubGraph(config=DataHubGraphConfig(server=gms_server))
        self.emitter = emitter if emitter is not None else DataHubRestEmitter(gms_server)
        self.actor_urn = "urn:li:corpuser:model_guardian"

    MAX_LINEAGE_HOPS = 4

    def trace_ml_models_with_depth(self, dataset_urn: str) -> Dict[str, int]:
        """
        Walk the DataHub lineage graph downstream from `dataset_urn` and return
        every ML model that transitively depends on it.

        A table is almost never wired straight to a model. The real shape is

            dataset --Consumes--> dataJob (training run) --TrainedBy--> mlModel

        so a single-hop lookup finds nothing. This does a breadth-first walk of
        up to MAX_LINEAGE_HOPS hops and collects mlModel / mlFeatureTable nodes
        along the way.

        Returns {model_urn: hop_distance}. Empty when nothing downstream is a
        model — a real answer, not a failure: the caller then allows the change.
        """
        visited = self.walk_downstream(dataset_urn)
        ml_models = {
            u: d for u, d in visited.items()
            if u.startswith("urn:li:mlModel:") or u.startswith("urn:li:mlFeatureTable:")
        }
        log.info(f"Found {len(ml_models)} downstream ML asset(s): {list(ml_models)}")
        return ml_models

    def walk_downstream(self, dataset_urn: str) -> Dict[str, int]:
        """Every node downstream of `dataset_urn`, mapped to its hop distance."""
        log.info(f"Tracing downstream lineage for {dataset_urn}")

        visited: Dict[str, int] = {}
        seen = {dataset_urn}
        frontier = [dataset_urn]

        for hop in range(self.MAX_LINEAGE_HOPS):
            if not frontier:
                break
            try:
                result = self.graph.scroll_lineage(
                    urns=frontier,
                    direction=LineageDirection.DOWNSTREAM,
                    count=200,
                )
            except Exception as e:
                # Surface the failure instead of silently substituting fake data:
                # a wrong "all clear" is worse than an error the operator can see.
                log.error(f"Lineage query failed at hop {hop}: {e}")
                raise LineageUnavailable(str(e)) from e

            next_frontier = []
            for rel in result.relationships:
                urn = rel.downstream_urn
                if not urn or urn in seen:
                    continue
                seen.add(urn)
                next_frontier.append(urn)
                visited[urn] = hop + 1

            frontier = next_frontier

        return visited

    def resolve_impacted_features(
        self, dataset_urn: str, removed_columns: List[str], downstream: Dict[str, int]
    ) -> List[Dict[str, str]]:
        """Name the individual ML features that die with the removed columns.

        Table-level lineage can only say "a model downstream is affected".
        The fine-grained lineage on each downstream dataset records which source
        *column* each feature is computed from, along with the transform, so the
        guard can report `customers.email -> email_domain` instead of a vague
        table-level warning. That mapping is the thing an ML engineer acts on.

        schemaField URNs are not indexed by the lineage endpoint, so this reads
        the fineGrainedLineages off each downstream dataset's upstreamLineage
        aspect rather than trying to traverse field to field.
        """
        wanted = {
            builder.make_schema_field_urn(dataset_urn, col): col for col in removed_columns
        }
        if not wanted:
            return []

        impacted: List[Dict[str, str]] = []
        for urn in [u for u in downstream if u.startswith("urn:li:dataset:")]:
            try:
                aspect = self.graph.get_aspect(entity_urn=urn, aspect_type=UpstreamLineageClass)
            except Exception as e:
                log.warning(f"Could not read fine-grained lineage on {urn}: {e}")
                continue
            for fine in (getattr(aspect, "fineGrainedLineages", None) or []):
                hits = [f for f in (fine.upstreams or []) if f in wanted]
                if not hits:
                    continue
                for downstream_field in (fine.downstreams or []):
                    impacted.append({
                        "source_column": wanted[hits[0]],
                        "feature_dataset": urn.split(",")[1] if "," in urn else urn,
                        "feature_dataset_urn": urn,
                        "feature": downstream_field.rsplit(",", 1)[-1].rstrip(")"),
                        "transform": fine.transformOperation or "",
                    })

        log.info(f"{len(impacted)} feature(s) derive from the removed column(s)")
        return impacted

    # Fallback only, for tables with no column-level lineage recorded: a model
    # within this many hops is treated as directly dependent.
    DIRECT_HOP_LIMIT = 2

    def trace_to_ml_models(self, dataset_urn: str) -> List[str]:
        """Downstream ML models, nearest first."""
        depths = self.trace_ml_models_with_depth(dataset_urn)
        return sorted(depths, key=lambda u: (depths[u], u))

    def direct_ml_models(self, depths: Dict[str, int]) -> List[str]:
        """Subset of `depths` that trains directly on the changed table."""
        return [u for u, d in depths.items() if d <= self.DIRECT_HOP_LIMIT]

    def annotate_feature_importance(self, impacted_features: List[Dict[str, Any]],
                                    model_urns: List[str]) -> None:
        """Attach each destroyed feature's measured importance, in place.

        ml/train.py publishes permutation importance to DataHub as training
        metrics named `importance/<feature>`. Reading them back turns a blanket
        "this is breaking" into advice an engineer can weigh: a feature the
        model barely uses still crashes the pipeline, but it does not have to
        block the roadmap — it has to be removed from the training job in the
        same change.

        Silent when the model has no published metrics; an unmeasured feature
        is reported as unknown rather than assumed unimportant.
        """
        from datahub.metadata.schema_classes import MLModelPropertiesClass

        measured: Dict[str, float] = {}
        for urn in model_urns:
            try:
                props = self.graph.get_aspect(entity_urn=urn, aspect_type=MLModelPropertiesClass)
            except Exception as e:
                log.warning(f"Could not read model metrics for {urn}: {e}")
                continue
            for metric in (getattr(props, "trainingMetrics", None) or []):
                name = getattr(metric, "name", "") or ""
                if not name.startswith("importance/"):
                    continue
                try:
                    measured[name.split("/", 1)[1]] = float(metric.value)
                except (TypeError, ValueError):
                    continue

        for feature in impacted_features:
            if feature["feature"] in measured:
                feature["importance"] = measured[feature["feature"]]

    def models_trained_on_features(self, impacted_features: List[Dict[str, str]]) -> List[str]:
        """Models that consume a feature derived from a removed column.

        Hop distance stopped being a usable proxy for "directly affected" once
        feature tables sit between the table and the training job: the model is
        three hops out but its input genuinely disappears. Confirmed impact is
        better defined by evidence than by distance — if a feature computed
        from the dropped column feeds this model, the model is affected, however
        many hops away it sits.
        """
        models: Dict[str, None] = {}
        for feature_dataset in {f["feature_dataset_urn"] for f in impacted_features}:
            try:
                downstream = self.walk_downstream(feature_dataset)
            except LineageUnavailable:
                continue
            for urn in downstream:
                if urn.startswith("urn:li:mlModel:") or urn.startswith("urn:li:mlFeatureTable:"):
                    models[urn] = None
        return sorted(models)

    def assess_impact(self, old_fields: List[Dict], new_fields: List[Dict], impacted_models: list):
        """
        Deterministically compare old and new schema.
        Returns a tuple of (violations, missing_columns)
        """
        violations = []
        missing_columns = []
        old_map = {f['name']: f['type'] for f in old_fields}
        new_map = {f['name']: f['type'] for f in new_fields}

        for col_name, old_type in old_map.items():
            if col_name not in new_map:
                missing_columns.append(col_name)
                violations.append(f"CRITICAL: Column '{col_name}' was removed but is required by downstream ML models.")
            elif new_map[col_name] != old_type:
                violations.append(f"CRITICAL: Column '{col_name}' changed type from {old_type} to {new_map[col_name]}.")
                
        return violations, missing_columns

class AgentReasoner:
    @staticmethod
    def analyze_impact(graph, dataset_urn: str, missing_columns: list, ml_models: list,
                       direct_models: Optional[list] = None,
                       impacted_features: Optional[list] = None) -> dict:
        """
        Queries DataHub Graph for the real semantics (e.g. Glossary Terms) of the dropped columns
        and generates a dynamic AI impact report.
        """
        col_names = ", ".join(missing_columns)
        model_names = ", ".join([m.split(',')[-2] for m in ml_models])

        # 1. LIVE DATAHUB QUERY.
        # Field-level and dataset-level terms are kept apart on purpose. Only a
        # term attached to a *removed column* justifies a claim about that
        # column; a dataset-level term describes the table as a whole. Merging
        # them produced sentences like "the removed column 'email' carries the
        # term 'customer_segment'", which is simply not what the graph says.
        field_terms_by_col: Dict[str, List[str]] = {}
        dataset_terms: List[str] = []
        if graph:
            try:
                from datahub.metadata.schema_classes import GlossaryTermsClass
                aspect = graph.get_aspect(entity_urn=dataset_urn, aspect_type=GlossaryTermsClass)
                if aspect and getattr(aspect, 'terms', None):
                    for t in aspect.terms:
                        term_urn = getattr(t, 'urn', str(t))
                        dataset_terms.append(term_urn.split(':')[-1])

                # Field-level glossary terms live in EditableSchemaMetadata.
                from datahub.metadata.schema_classes import EditableSchemaMetadataClass
                schema_metadata = graph.get_aspect(entity_urn=dataset_urn, aspect_type=EditableSchemaMetadataClass)
                if schema_metadata and getattr(schema_metadata, 'editableSchemaFieldInfo', None):
                    for field_info in schema_metadata.editableSchemaFieldInfo:
                        field_path = getattr(field_info, 'fieldPath', '')
                        if field_path not in missing_columns:
                            continue
                        field_terms = getattr(field_info, 'glossaryTerms', None)
                        for t in (getattr(field_terms, 'terms', None) or []):
                            t_val = getattr(t, 'urn', t)
                            field_terms_by_col.setdefault(field_path, []).append(
                                str(t_val).split(':')[-1]
                            )
            except Exception as e:
                log.error(f"Failed to fetch real metadata for Agent: {e}")

        all_field_terms = sorted({t for terms in field_terms_by_col.values() for t in terms})
        semantic_context = ", ".join(all_field_terms) if all_field_terms else "Unknown semantics"

        # 2. Deterministic reasoning over what the graph actually returned.
        # Direct dependants read this table themselves; transitive ones reach it
        # through another table, so the blast radius differs and we say so.
        direct = [m for m in ml_models if m in direct_models] if direct_models is not None else ml_models
        transitive = [m for m in ml_models if m not in direct]
        direct_names = ", ".join(m.split(',')[-2] for m in direct) or "none"
        transitive_names = ", ".join(m.split(',')[-2] for m in transitive)

        lines = [f"Agent Analysis [LIVE DATA]: Column(s) '{col_names}' removed from {dataset_urn.split(',')[1]}."]

        if all_field_terms:
            per_col = "; ".join(
                f"'{c}' -> {', '.join(sorted(set(t)))}" for c, t in sorted(field_terms_by_col.items())
            )
            lines.append(f"Glossary terms on the removed column(s): {per_col}.")
        else:
            lines.append("No glossary terms are attached to the removed column(s) in DataHub.")

        if "PII" in all_field_terms:
            lines.append(
                f"This column is classified PII, which makes it an identity attribute: "
                f"dropping it breaks identity joins and triggers a governance review, "
                f"not just a schema migration."
            )
        elif any("Financial" in t for t in all_field_terms):
            lines.append(
                "This column is classified as financial data; downstream feature "
                "values will shift silently rather than fail loudly."
            )

        # Column-level consequence, when the graph records one. This is the
        # sharpest thing the agent can say: not "a model is affected" but
        # "this specific feature stops existing".
        if impacted_features:
            described = "; ".join(
                f"{f['feature']} ({f['transform']})" if f['transform'] else f['feature']
                for f in impacted_features
            )
            lines.append(
                f"Fine-grained lineage shows {len(impacted_features)} feature(s) computed "
                f"from the removed column(s): {described}. These stop being computable."
            )

            # Separate "the model needs this" from "the pipeline needs this".
            # Conflating them either blocks harmless cleanups or waves through
            # a change that quietly degrades predictions.
            scored = [f for f in impacted_features if "importance" in f]
            if scored:
                ranked = ", ".join(
                    f"{f['feature']} {f['importance']:+.4f}"
                    for f in sorted(scored, key=lambda f: -f["importance"])
                )
                lines.append(f"Measured permutation importance: {ranked}.")
                if max(f["importance"] for f in scored) < 0.01:
                    lines.append(
                        "None of these features carry measurable signal, so accuracy "
                        "would not suffer - but the training job reads the column "
                        "directly and will fail outright. Drop the feature from the "
                        "pipeline in the same change and this becomes safe."
                    )
                else:
                    top = max(scored, key=lambda f: f["importance"])
                    lines.append(
                        f"'{top['feature']}' is load-bearing ({top['importance']:+.4f} R2 "
                        f"when shuffled); removing it degrades predictions as well as "
                        f"breaking the job."
                    )
        else:
            lines.append(
                "No column-level lineage is recorded for the removed column(s), so "
                "feature-level impact could not be established."
            )

        if impacted_features:
            lines.append(
                f"Models consuming those features: {direct_names}. This is confirmed "
                f"by column-level lineage, not inferred from table proximity."
            )
        else:
            lines.append(f"Models training directly on this table: {direct_names}.")
        if transitive:
            lines.append(
                f"Also downstream, without a column-level link to the removed "
                f"column(s): {transitive_names} (lower confidence)."
            )
        if dataset_terms:
            lines.append(f"Table-level terms (context only): {', '.join(sorted(set(dataset_terms)))}.")

        report = " ".join(lines)

        fix_suggestion = (
            f"Instead of dropping '{col_names}', deprecate it first to allow the ML team to migrate."
        )

        # The URN carries the platform instance ("fiction-retail.main.customers")
        # which is not part of the physical table name. Emit SQL that would
        # actually run.
        table = dataset_urn.split(',')[1].split('.')[-1]
        col_defs = ",\n".join(
            f"  ADD COLUMN {c} VARCHAR(255) /* RESTORED BY AGENT */" for c in missing_columns
        )
        comments = "\n".join(
            f"COMMENT ON COLUMN {table}.{c} IS 'DEPRECATED: pending ML migration';"
            for c in missing_columns
        )
        sql_patch = f"ALTER TABLE {table}\n{col_defs};\n{comments}"

        return {
            "ai_report": report,
            "fix_suggestion": fix_suggestion,
            "sql_patch": sql_patch,
            # Exposed so the UI can show what was actually read from the graph
            # rather than restating a hardcoded story.
            "semantic_context": semantic_context,
            "glossary_terms": all_field_terms,
            "field_terms_by_column": field_terms_by_col,
            "dataset_terms": sorted(set(dataset_terms)),
            "impacted_features": impacted_features or [],
        }

def merge_tags(guardian: "ModelGuardian", entity_urn: str, add=(), remove=()) -> List[str]:
    """Add/remove tags without discarding the ones already there.

    globalTags is a replace-style aspect: emitting it with a single tag drops
    every other tag on the entity. Writing `MLGuardBlocked` this way silently
    deleted the `pii` classification that add_metadata.py had set — the guard
    was destroying the very governance metadata it exists to protect.
    """
    existing: List[str] = []
    try:
        current = guardian.graph.get_aspect(entity_urn=entity_urn, aspect_type=GlobalTagsClass)
        if current and getattr(current, "tags", None):
            existing = [t.tag for t in current.tags]
    except Exception as e:
        log.warning(f"Could not read existing tags on {entity_urn}: {e}")

    merged = [t for t in existing if t not in set(remove)]
    for t in add:
        if t not in merged:
            merged.append(t)

    guardian.emitter.emit(
        MetadataChangeProposalWrapper(
            entityUrn=entity_urn,
            aspect=GlobalTagsClass(tags=[TagAssociationClass(tag=t) for t in merged]),
        )
    )
    return merged


def emit_assertion_result(guardian: "ModelGuardian", assertion_urn: str, dataset_urn: str,
                          result_type: str, note: str) -> None:
    """Append a run event so DataHub's Validation tab reflects the current state."""
    now_ms = int(time.time() * 1000)
    guardian.emitter.emit(
        MetadataChangeProposalWrapper(
            entityUrn=assertion_urn,
            aspect=AssertionRunEventClass(
                timestampMillis=now_ms,
                runId=f"model-guardian-{now_ms}",
                assertionUrn=assertion_urn,
                asserteeUrn=dataset_urn,
                status=AssertionRunStatusClass.COMPLETE,
                result=AssertionResultClass(type=result_type, nativeResults={"note": note}),
            ),
        )
    )


def schema_guard_assertion_urn(dataset_urn: str) -> str:
    """Stable assertion URN for the schema guard on `dataset_urn`.

    The dataset URN cannot be embedded directly: it contains ':', '(' and ','
    which are reserved in an assertion id, so GMS accepted the write but the
    entity was never addressable. Hashing keeps the id both legal and stable,
    so repeated blocks update one assertion instead of scattering new ones.
    """
    digest = hashlib.sha1(dataset_urn.encode("utf-8")).hexdigest()[:16]
    return builder.make_assertion_urn(f"schema-guard-{digest}")


def evaluate_schema_change(guardian: ModelGuardian, dataset_urn: str,
                           old_fields: List[Dict], new_fields: List[Dict]) -> Dict[str, Any]:
    """Decide whether a schema change is safe. Reads only; writes nothing.

    This is the single place the verdict is derived, so the REST webhook and
    the MCP server cannot drift apart. Callers that also want the decision
    recorded in DataHub pass the result to `record_block`.

    Raises LineageUnavailable if the graph cannot be reached — never guesses.
    """
    downstream = guardian.walk_downstream(dataset_urn)
    depths = {
        u: d for u, d in downstream.items()
        if u.startswith("urn:li:mlModel:") or u.startswith("urn:li:mlFeatureTable:")
    }
    impacted_models = sorted(depths, key=lambda u: (depths[u], u))

    if not impacted_models:
        return {
            "status": "ALLOWED",
            "dataset": dataset_urn,
            "reason": "No downstream ML models found.",
        }

    violations, missing_columns = guardian.assess_impact(old_fields, new_fields, impacted_models)
    if not violations:
        return {
            "status": "ALLOWED",
            "dataset": dataset_urn,
            "reason": "Schema changes are non-breaking for downstream ML.",
            "impacted_model_names": [m.split(',')[-2] for m in impacted_models],
        }

    # A retyped column breaks its features just as surely as a dropped one:
    # SPLIT(email,'@') does not survive email becoming an INT. Looking only at
    # removals reported "no column-level lineage" for exactly the changes that
    # corrupt a model quietly instead of loudly.
    old_types = {f["name"]: f["type"] for f in old_fields}
    new_types = {f["name"]: f["type"] for f in new_fields}
    retyped = [c for c, t in old_types.items() if c in new_types and new_types[c] != t]
    affected_columns = missing_columns + retyped

    impacted_features = guardian.resolve_impacted_features(
        dataset_urn, affected_columns, downstream
    )

    # Prefer evidence over distance: a model linked to a removed column by
    # column-level lineage is confirmed affected however far away it sits.
    confirmed = guardian.models_trained_on_features(impacted_features)
    if confirmed:
        direct_models = [m for m in impacted_models if m in set(confirmed)]
    else:
        direct_models = guardian.direct_ml_models(depths)

    # How much each destroyed feature actually mattered to the model.
    guardian.annotate_feature_importance(impacted_features, direct_models)

    agent_analysis = AgentReasoner.analyze_impact(
        guardian.graph, dataset_urn, affected_columns, impacted_models,
        direct_models, impacted_features,
    )

    return {
        "status": "BLOCKED",
        "dataset": dataset_urn,
        "violations": violations,
        "missing_columns": missing_columns,
        # Resolved live from the lineage graph, not assumed.
        "impacted_models": impacted_models,
        "impacted_model_names": [m.split(',')[-2] for m in impacted_models],
        "direct_models": direct_models,
        "direct_model_names": [m.split(',')[-2] for m in direct_models],
        "impacted_features": impacted_features,
        "agent": agent_analysis,
        "required_action": "Human review required via the Control Center.",
    }


def record_block(guardian: ModelGuardian, report: Dict[str, Any]) -> Dict[str, Any]:
    """Write a BLOCKED verdict back into DataHub as a tag and failed assertion."""
    dataset_urn = report["dataset"]
    violations = report["violations"]
    agent_analysis = report["agent"]
    log.info(f"Blocking change on {dataset_urn}. Violations: {violations}")

    # 1. Apply a Tag to visually mark it as BLOCKED
    merge_tags(
        guardian,
        dataset_urn,
        add=["urn:li:tag:MLGuardBlocked"],
        remove=["urn:li:tag:MLGuardApproved"],
    )

    # 2. Append-only log via a failed schema Assertion.
    assertion_urn = schema_guard_assertion_urn(dataset_urn)

    assertion_info = AssertionInfoClass(
        type=AssertionTypeClass.DATA_SCHEMA,
        description="[Agent Report] " + agent_analysis['ai_report'] + " | Violations: " + " | ".join(violations),
        customProperties={
            "dataset": dataset_urn,
            "agent_fix_suggestion": agent_analysis['fix_suggestion'],
            "agent_sql_patch": agent_analysis['sql_patch']
        }
    )
    guardian.emitter.emit(MetadataChangeProposalWrapper(entityUrn=assertion_urn, aspect=assertion_info))

    # AssertionInfo only declares that the check exists. Without a run event
    # carrying a FAILURE result there is nothing for DataHub to show as failed.
    now_ms = int(time.time() * 1000)
    guardian.emitter.emit(
        MetadataChangeProposalWrapper(
            entityUrn=assertion_urn,
            aspect=AssertionRunEventClass(
                timestampMillis=now_ms,
                runId=f"model-guardian-{now_ms}",
                assertionUrn=assertion_urn,
                asserteeUrn=dataset_urn,
                status=AssertionRunStatusClass.COMPLETE,
                result=AssertionResultClass(
                    type=AssertionResultTypeClass.FAILURE,
                    actualAggValue=None,
                    nativeResults={"violations": " | ".join(violations)},
                ),
            ),
        )
    )

    log.info(f"Block action recorded in DataHub for {dataset_urn} as {assertion_urn}")

    return {**report, "assertion": assertion_urn}

# Exposed as methods so callers can work with a guardian instance alone.
ModelGuardian.evaluate_schema_change = evaluate_schema_change
ModelGuardian.record_block = record_block
