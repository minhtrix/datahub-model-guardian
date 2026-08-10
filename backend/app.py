from fastapi import FastAPI, HTTPException, Body
from pydantic import BaseModel
from typing import List, Dict, Any, Optional
from .guard import ModelGuardian, LineageUnavailable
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
        depths = guardian.trace_ml_models_with_depth(request.dataset_urn)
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
    report = get_guardian().block_change(
        request.dataset_urn, violations, impacted_models, missing_columns, direct_models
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
    
    # Append-only Log to DataHub: Remove the Block Tag and add a Note/Assertion Success
    # 1. Remove "MLGuardBlocked" tag (simulated here by adding "MLGuardApproved" instead)
    from datahub.metadata.schema_classes import TagAssociationClass, GlobalTagsClass
    from datahub.emitter.mcp import MetadataChangeProposalWrapper
    
    mcp_tag = MetadataChangeProposalWrapper(
        entityUrn=request.dataset_urn,
        aspect=GlobalTagsClass(tags=[TagAssociationClass(tag="urn:li:tag:MLGuardApproved")]),
    )
    get_guardian().emitter.emit(mcp_tag)
    
    return {"status": "APPROVED", "dataset": request.dataset_urn, "actor": request.approver}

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

        result = subprocess.run(
            cmd, 
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 
            capture_output=True, 
            text=True,
            check=True
        )
        return {"status": "SUCCESS", "output": result.stdout}
    except subprocess.CalledProcessError as e:
        log.error(f"Script failed: {e.stderr}")
        raise HTTPException(status_code=500, detail=f"Script failed: {e.stderr}")

