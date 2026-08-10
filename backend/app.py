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
from .github_gate import GitHubGate, GitHubGateError
from datahub.metadata.schema_classes import AssertionResultTypeClass
from urllib.parse import quote
import logging
import subprocess
import os
import sys
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="DataHub Model Guardian API")

DATAHUB_UI = os.environ.get("DATAHUB_UI", "http://localhost:9002")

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
    # Optional: when the caller is a real CI run, the verdict is published as a
    # commit status on this SHA so a breaking change blocks the merge button.
    repo: Optional[str] = None
    commit_sha: Optional[str] = None

class ApprovalRequest(BaseModel):
    dataset_urn: str
    approver: str
    reason: str
    # When given, the override also clears the blocking status on GitHub so the
    # merge button is released — otherwise a human approval in DataHub would
    # leave CI red and the two systems would disagree.
    repo: Optional[str] = None
    commit_sha: Optional[str] = None

@app.post("/webhook/schema-change")
async def handle_schema_change(request: SchemaChangeRequest):
    """
    Simulates receiving a webhook when a dataset schema is changed (e.g. via dbt or Airflow).
    """
    log.info(f"Received schema change event for {request.dataset_urn}")

    guardian = get_guardian()
    try:
        report = guardian.evaluate_schema_change(
            request.dataset_urn, request.old_fields, request.new_fields
        )
    except LineageUnavailable as e:
        # The graph is the only source of truth here. If it is unreachable we
        # cannot say the change is safe, so we fail loudly instead of allowing.
        raise HTTPException(
            status_code=503,
            detail=f"DataHub lineage unavailable, refusing to rule on this change: {e}",
        )

    # Only a block gets written back to DataHub.
    if report["status"] == "BLOCKED":
        report = guardian.record_block(report)

    # Publish to GitHub when the caller identified a commit. A failure here is
    # reported but does not change the verdict: the decision is already made
    # and recorded in DataHub, and swallowing it would hide a broken gate.
    if request.repo and request.commit_sha:
        gate = GitHubGate(request.repo)
        try:
            report["github"] = await gate.publish(
                request.commit_sha,
                report,
                target_url=DATAHUB_UI + "/dataset/" + quote(request.dataset_urn, safe=""),
            )
        except GitHubGateError as e:
            log.error(f"Could not publish verdict to GitHub: {e}")
            report["github"] = {"error": str(e)}

    return report

@app.post("/gate/approve")
async def approve_change(request: ApprovalRequest):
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

    result = {
        "status": "APPROVED",
        "dataset": request.dataset_urn,
        "actor": request.approver,
        "tags": tags,
        "assertion": assertion_urn,
    }

    # Release the merge button, recording who accepted the risk.
    if request.repo and request.commit_sha:
        try:
            result["github"] = await GitHubGate(request.repo).publish(
                request.commit_sha,
                {
                    "status": "ALLOWED",
                    "reason": f"Override by {request.approver}: {request.reason}",
                },
            )
        except GitHubGateError as e:
            log.error(f"Could not clear the GitHub status: {e}")
            result["github"] = {"error": str(e)}

    return result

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

