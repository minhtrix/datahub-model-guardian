from fastapi import FastAPI, HTTPException, Body
from pydantic import BaseModel
from typing import List, Dict, Any, Optional
from .guard import (
    ModelGuardian,
    LineageUnavailable,
    merge_tags,
    emit_assertion_result,
    schema_guard_assertion_urn,
)
from datahub.metadata.schema_classes import AssertionResultTypeClass
import logging
import subprocess
import os
import sys
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="DataHub Model Guardian API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

_guardian: Optional[ModelGuardian] = None


def get_guardian() -> ModelGuardian:
    """Build the guardian on first use.

    Connecting at import time meant the API could not even start unless
    DataHub was already up, which inverts the intended startup order.
    """
    global _guardian
    if _guardian is None:
        _guardian = ModelGuardian(os.environ.get("DATAHUB_GMS", "http://localhost:8080"))
    return _guardian

class SchemaChangeRequest(BaseModel):
    dataset_urn: str
    old_fields: List[Dict[str, Any]]
    new_fields: List[Dict[str, Any]]
    actor: str

class ApprovalRequest(BaseModel):
    dataset_urn: str
    approver: str
    reason: str

@app.post("/webhook/schema-change")
def handle_schema_change(request: SchemaChangeRequest):
    """
    Simulates receiving a webhook when a dataset schema is changed (e.g. via dbt or Airflow).
    """
    log.info(f"Received schema change event for {request.dataset_urn}")

    # 1. TRACE: Sind ML-Modelle betroffen?
    try:
        guardian = get_guardian()
        downstream = guardian.walk_downstream(request.dataset_urn)
        depths = {
            u: d for u, d in downstream.items()
            if u.startswith("urn:li:mlModel:") or u.startswith("urn:li:mlFeatureTable:")
        }
        impacted_models = sorted(depths, key=lambda u: (depths[u], u))
        direct_models = guardian.direct_ml_models(depths)
    except LineageUnavailable as e:
        # The graph is the only source of truth here. If it is unreachable we
        # cannot say the change is safe, so we fail loudly instead of allowing.
        raise HTTPException(
            status_code=503,
            detail=f"DataHub lineage unavailable, refusing to rule on this change: {e}",
        )
    if not impacted_models:
        return {"status": "ALLOWED", "reason": "No downstream ML models found."}
        
    # 2. ASSESS: Invarianten deterministisch prüfen
    violations, missing_columns = get_guardian().assess_impact(request.old_fields, request.new_fields, impacted_models)
    if not violations:
        return {"status": "ALLOWED", "reason": "Schema changes are non-breaking for downstream ML."}
        
    # 3. BLOCK: Kritische Änderungen blockieren und DataHub updaten
    # Column-level blast radius: which individual features stop being computable.
    impacted_features = guardian.resolve_impacted_features(
        request.dataset_urn, missing_columns, downstream
    )

    # Prefer evidence over distance. If fine-grained lineage proves a model
    # trains on a feature built from a removed column, that model is confirmed
    # affected regardless of hop count; hops are only the fallback.
    confirmed = guardian.models_trained_on_features(impacted_features)
    if confirmed:
        direct_models = [m for m in impacted_models if m in set(confirmed)]

    report = guardian.block_change(
        request.dataset_urn, violations, impacted_models, missing_columns,
        direct_models, impacted_features,
    )
    
    # Return 422 to inform the calling system (e.g. CI/CD Pipeline) that the change is rejected
    # In a real webhook, we might just return 200 with the payload, depending on the architecture.
    return report

@app.post("/gate/approve")
def approve_change(request: ApprovalRequest):
    """
    GATE: Endpoint for the Human-in-the-Loop to override the block.
    Called by the Stitch UI.
    """
    log.info(f"Human override triggered by {request.approver} for {request.dataset_urn}. Reason: {request.reason}")
    
    guardian = get_guardian()

    # Swap the block tag for the approval, leaving every other tag intact.
    tags = merge_tags(
        guardian,
        request.dataset_urn,
        add=["urn:li:tag:MLGuardApproved"],
        remove=["urn:li:tag:MLGuardBlocked"],
    )

    # Close out the assertion too. Without this the Validation tab stays red
    # forever and the human decision is invisible to anyone reading DataHub.
    assertion_urn = schema_guard_assertion_urn(request.dataset_urn)
    emit_assertion_result(
        guardian,
        assertion_urn,
        request.dataset_urn,
        AssertionResultTypeClass.SUCCESS,
        f"Overridden by {request.approver}: {request.reason}",
    )

    return {
        "status": "APPROVED",
        "dataset": request.dataset_urn,
        "actor": request.approver,
        "tags": tags,
        "assertion": assertion_urn,
    }

class ScriptRunRequest(BaseModel):
    script_name: str
    args: List[str] = []

@app.post("/api/run-script")
def run_script(request: ScriptRunRequest):
    allowed_scripts = [
        "add_pii_term.py", 
        "seed_data.py", 
        "fiction-retail/add_lineage.py",
        "fiction-retail/add_metadata.py",
        "fiction-retail/add_ml_models.py",
        "datahub" # for datahub ingest
    ]
    if request.script_name not in allowed_scripts:
        raise HTTPException(status_code=400, detail="Script not allowed")
    
    log.info(f"Running script: {request.script_name} {' '.join(request.args)}")
    try:
        # Use the interpreter that is running this API, so the demo works on
        # Windows, macOS and Linux without hardcoded venv paths.
        if request.script_name == "datahub":
            # `datahub` is a console script; invoking it via -m keeps us on the
            # same interpreter instead of relying on it being on PATH.
            cmd = [sys.executable, "-m", "datahub.entrypoints"] + request.args
        else:
            cmd = [sys.executable, request.script_name] + request.args

        # The seed scripts print check marks and arrows. When their stdout is a
        # pipe rather than a console, Python picks the legacy locale encoding
        # (cp1252 on Windows) and the child dies on UnicodeEncodeError before it
        # does any real work. Force UTF-8 on both ends.
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}

        result = subprocess.run(
            cmd,
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            check=True,
        )
        return {"status": "SUCCESS", "output": result.stdout}
    except subprocess.CalledProcessError as e:
        log.error(f"Script failed: {e.stderr}")
        raise HTTPException(status_code=500, detail=f"Script failed: {e.stderr}")

