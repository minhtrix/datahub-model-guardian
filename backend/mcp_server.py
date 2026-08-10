#!/usr/bin/env python3
"""
MCP server for DataHub Model Guardian.

Exposes the guard as tools any MCP client (Claude Code, Claude Desktop, Cursor)
can call, so an agent about to write a migration can ask whether it is safe
*before* opening the pull request, instead of finding out in CI.

    python -m backend.mcp_server            # stdio
    python -m backend.mcp_server --http     # streamable HTTP on :8765

The tools reuse `ModelGuardian` directly rather than calling the REST API, so
the verdict an agent gets is produced by exactly the same code path as the
CI/CD webhook. Every answer is derived from the live DataHub graph; when the
graph is unreachable the tools say so rather than reporting "safe".
"""

import json
import os
import sys
from typing import Any, Dict, List, Optional

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

from .guard import LineageUnavailable, ModelGuardian

DEFAULT_GMS = os.environ.get("DATAHUB_GMS", "http://localhost:8080")

mcp = MCPServer(
    "datahub_model_guardian_mcp",
    instructions=(
        "Tools for checking whether a change to a data table would break "
        "downstream machine learning models, using DataHub lineage and "
        "governance metadata. Call guardian_check_schema_change before "
        "proposing any migration that drops or retypes a column."
    ),
)

_guardian: Optional[ModelGuardian] = None


def _get_guardian() -> ModelGuardian:
    """Connect lazily so the server starts even when DataHub is still booting."""
    global _guardian
    if _guardian is None:
        _guardian = ModelGuardian(DEFAULT_GMS)
    return _guardian


def _error(message: str, hint: str) -> str:
    """Errors an agent can act on, not just read."""
    return json.dumps({"error": message, "suggestion": hint}, indent=2)


def _unavailable(e: Exception) -> str:
    return _error(
        f"DataHub lineage is unavailable: {e}",
        f"Check that DataHub GMS is reachable at {DEFAULT_GMS}. The guard "
        f"refuses to rule on a change it cannot verify, so treat this as "
        f"'unknown', not 'safe'.",
    )


class SchemaField(BaseModel):
    """One column in a table schema."""
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(..., description="Column name, e.g. 'email'", min_length=1)
    type: str = Field(..., description="Column type, e.g. 'VARCHAR' or 'INT'", min_length=1)


class CheckSchemaChangeInput(BaseModel):
    """Input for a full before/after schema comparison."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    dataset_urn: str = Field(
        ...,
        description=(
            "DataHub dataset URN, e.g. "
            "urn:li:dataset:(urn:li:dataPlatform:sqlite,fiction-retail.main.customers,PROD)"
        ),
        min_length=10,
    )
    old_fields: List[SchemaField] = Field(..., description="Schema before the change")
    new_fields: List[SchemaField] = Field(..., description="Schema after the change")


class DropColumnsInput(BaseModel):
    """Input for the common 'what breaks if I drop these columns' question."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    dataset_urn: str = Field(..., description="DataHub dataset URN of the table", min_length=10)
    columns: List[str] = Field(
        ..., description="Column names to be dropped, e.g. ['email']", min_length=1
    )


class DatasetInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    dataset_urn: str = Field(..., description="DataHub dataset URN of the table", min_length=10)


def _verdict_payload(report: Dict[str, Any]) -> Dict[str, Any]:
    """Trim the internal report to what an agent needs to decide and explain."""
    if report["status"] == "ALLOWED":
        return {
            "verdict": "ALLOWED",
            "dataset": report.get("dataset"),
            "reason": report.get("reason"),
        }
    agent = report.get("agent", {})
    return {
        "verdict": "BLOCKED",
        "dataset": report["dataset"],
        "violations": report["violations"],
        "removed_columns": report["missing_columns"],
        "confirmed_models": report["direct_model_names"],
        "other_downstream_models": [
            m for m in report["impacted_model_names"] if m not in report["direct_model_names"]
        ],
        "destroyed_features": [
            {
                "source_column": f["source_column"],
                "feature": f["feature"],
                "transform": f["transform"],
            }
            for f in report.get("impacted_features", [])
        ],
        "glossary_terms_on_removed_columns": agent.get("field_terms_by_column", {}),
        "explanation": agent.get("ai_report"),
        "recommended_fix": agent.get("fix_suggestion"),
        "suggested_sql": agent.get("sql_patch"),
    }


@mcp.tool(
    name="guardian_check_schema_change",
    title="Check whether a schema change breaks ML models",
    annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
    ),
)
async def guardian_check_schema_change(params: CheckSchemaChangeInput) -> str:
    """Decide whether a proposed schema change is safe for downstream ML models.

    Compares a before/after column list against DataHub's lineage and governance
    metadata. Use this before proposing a migration that drops or retypes a
    column. Reads only — nothing is written to DataHub.

    Args:
        params: dataset_urn plus the old_fields and new_fields column lists.

    Returns:
        str: JSON with either
        {"verdict": "ALLOWED", "dataset": str, "reason": str}
        or
        {
          "verdict": "BLOCKED",
          "violations": [str],
          "removed_columns": [str],
          "confirmed_models": [str],        # linked by column-level lineage
          "other_downstream_models": [str], # downstream, weaker evidence
          "destroyed_features": [{"source_column", "feature", "transform"}],
          "glossary_terms_on_removed_columns": {column: [term]},
          "explanation": str,
          "recommended_fix": str,
          "suggested_sql": str
        }
        On failure: {"error": str, "suggestion": str}

    Examples:
        - "Is it safe to drop customers.email?" -> old_fields with email, new_fields without.
        - Don't use to actually apply a change; this only evaluates it.
    """
    try:
        report = _get_guardian().evaluate_schema_change(
            params.dataset_urn,
            [f.model_dump() for f in params.old_fields],
            [f.model_dump() for f in params.new_fields],
        )
    except LineageUnavailable as e:
        return _unavailable(e)
    except Exception as e:
        return _error(f"Unexpected failure: {type(e).__name__}: {e}",
                      "Verify the dataset URN exists in DataHub.")
    return json.dumps(_verdict_payload(report), indent=2)


@mcp.tool(
    name="guardian_check_column_drop",
    title="Check the impact of dropping columns",
    annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
    ),
)
async def guardian_check_column_drop(params: DropColumnsInput) -> str:
    """Report what breaks if the named columns are dropped from a table.

    A convenience wrapper over guardian_check_schema_change for the common case
    where you know the columns but not the full schema: the current schema is
    read from DataHub and the named columns are removed from it.

    Args:
        params: dataset_urn plus the list of column names to drop.

    Returns:
        str: Same JSON shape as guardian_check_schema_change.
             {"error", "suggestion"} if the dataset has no schema in DataHub.

    Examples:
        - "What breaks if I drop email and phone from customers?"
        - Prefer this over guardian_check_schema_change when you have not
          already computed a before/after schema.
    """
    from datahub.metadata.schema_classes import SchemaMetadataClass

    guardian = _get_guardian()
    try:
        schema = guardian.graph.get_aspect(
            entity_urn=params.dataset_urn, aspect_type=SchemaMetadataClass
        )
    except Exception as e:
        return _unavailable(e)

    if not schema or not getattr(schema, "fields", None):
        return _error(
            f"No schema found in DataHub for {params.dataset_urn}.",
            "Ingest the dataset first, or check the URN. Dataset URNs from the "
            "sqlalchemy source look like <instance>.<schema>.<table>.",
        )

    old_fields = [{"name": f.fieldPath, "type": f.nativeDataType or "UNKNOWN"} for f in schema.fields]
    known = {f["name"] for f in old_fields}
    unknown = [c for c in params.columns if c not in known]
    if unknown:
        return _error(
            f"Column(s) not present in the current schema: {', '.join(unknown)}.",
            f"Available columns: {', '.join(sorted(known))}",
        )

    new_fields = [f for f in old_fields if f["name"] not in set(params.columns)]
    try:
        report = guardian.evaluate_schema_change(params.dataset_urn, old_fields, new_fields)
    except LineageUnavailable as e:
        return _unavailable(e)
    return json.dumps(_verdict_payload(report), indent=2)


@mcp.tool(
    name="guardian_list_downstream_models",
    title="List ML models downstream of a table",
    annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
    ),
)
async def guardian_list_downstream_models(params: DatasetInput) -> str:
    """List every ML model that transitively depends on a table.

    Walks DataHub lineage downstream through training jobs and feature tables.
    Use this to understand a table's ML blast radius without proposing a change.

    Args:
        params: dataset_urn of the table.

    Returns:
        str: JSON {"dataset": str, "count": int,
                   "models": [{"name": str, "urn": str, "hops": int}]}
             An empty list means nothing downstream is an ML model.
    """
    try:
        depths = _get_guardian().trace_ml_models_with_depth(params.dataset_urn)
    except LineageUnavailable as e:
        return _unavailable(e)

    models = [
        {"name": urn.split(",")[-2], "urn": urn, "hops": hops}
        for urn, hops in sorted(depths.items(), key=lambda kv: (kv[1], kv[0]))
    ]
    return json.dumps(
        {"dataset": params.dataset_urn, "count": len(models), "models": models}, indent=2
    )


def main() -> None:
    if "--http" in sys.argv:
        mcp.settings.port = int(os.environ.get("MCP_PORT", "8765"))
        mcp.run(transport="streamable-http")
    else:
        mcp.run()


if __name__ == "__main__":
    main()
