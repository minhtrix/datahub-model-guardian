from fastapi import FastAPI, HTTPException, Body
from pydantic import BaseModel
from typing import List, Dict, Any
from .guard import ModelGuardian
import logging

app = FastAPI(title="DataHub Model Guardian API")
guardian = ModelGuardian()
log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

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
    impacted_models = guardian.trace_to_ml_models(request.dataset_urn)
    if not impacted_models:
        return {"status": "ALLOWED", "reason": "No downstream ML models found."}
        
    # 2. ASSESS: Invarianten deterministisch prüfen
    violations, missing_columns = guardian.assess_impact(request.old_fields, request.new_fields, impacted_models)
    if not violations:
        return {"status": "ALLOWED", "reason": "Schema changes are non-breaking for downstream ML."}
        
    # 3. BLOCK: Kritische Änderungen blockieren und DataHub updaten
    report = guardian.block_change(request.dataset_urn, violations, impacted_models, missing_columns)
    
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
    guardian.emitter.emit(mcp_tag)
    
    return {"status": "APPROVED", "dataset": request.dataset_urn, "actor": request.approver}
