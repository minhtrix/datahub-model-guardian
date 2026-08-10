#!/usr/bin/env python3
"""
Register the downstream ML models for the fiction-retail dataset in DataHub.

Run AFTER ingestion and lineage (from the repository root):
    datahub ingest -c fiction-retail/ingest.yaml
    python fiction-retail/add_metadata.py
    python fiction-retail/add_lineage.py
    python fiction-retail/add_ml_models.py

Supports: --dry-run

Why a training job sits in the middle
-------------------------------------
DataHub does not accept an `upstreamLineage` aspect on an mlModel entity
(GMS answers 422 "Unknown aspect upstreamLineage for entity mlModel").
The modelled path from a table to a model is therefore:

    Dataset  --inputs-->  DataJob (training run)  --trainingJobs-->  MLModel

That is what Model Guardian traverses at request time: it never assumes a
model exists, it walks this graph. Without this script the guard correctly
reports "no downstream ML models" and allows every schema change.
"""

import sys

import datahub.emitter.mce_builder as builder
from datahub.emitter.mcp import MetadataChangeProposalWrapper
from datahub.emitter.rest_emitter import DatahubRestEmitter
from datahub.metadata.schema_classes import (
    DataFlowInfoClass,
    DataJobInfoClass,
    DataJobInputOutputClass,
    MLModelPropertiesClass,
)

DATAHUB_SERVER = "http://localhost:8080"
PLATFORM = "sqlite"
DEFAULT_INSTANCE = "fiction-retail"
ORCHESTRATOR = "airflow"
FLOW_ID = "ml_training_pipeline"
MODEL_PLATFORM = "mlflow"

# model_id -> (description, [tables the training job reads])
#
# customer_ltv_model is the one the demo blocks on: it reads `customers`,
# which is where the PII-tagged `email` column lives.
ML_MODELS = {
    "customer_ltv_model": (
        "Predicts 12-month customer lifetime value. Joins order history onto "
        "customer identity; `customers.email` is the identity join key.",
        ["customers", "orders", "order_items"],
    ),
    "demand_forecast_model": (
        "Forecasts per-SKU weekly demand for warehouse replenishment.",
        ["products", "inventory", "orders"],
    ),
}


def dataset_urn(table: str) -> str:
    # Must match what the sqlalchemy source emits: <instance>.<schema>.<table>
    return builder.make_dataset_urn(
        platform=PLATFORM,
        name=f"{DEFAULT_INSTANCE}.main.{table}",
        env="PROD",
    )


def emit_model(emitter, model_id: str, description: str, tables: list, dry_run: bool):
    job_id = f"train_{model_id}"
    flow_urn = builder.make_data_flow_urn(ORCHESTRATOR, FLOW_ID, "PROD")
    job_urn = builder.make_data_job_urn(ORCHESTRATOR, FLOW_ID, job_id, "PROD")
    model_urn = builder.make_ml_model_urn(MODEL_PLATFORM, model_id, "PROD")
    inputs = [dataset_urn(t) for t in tables]

    if dry_run:
        print(f"  [dry-run] {model_id}")
        print(f"            job   {job_urn}")
        print(f"            reads {', '.join(tables)}")
        return

    # 1. The pipeline the training job belongs to.
    emitter.emit(
        MetadataChangeProposalWrapper(
            entityUrn=flow_urn,
            aspect=DataFlowInfoClass(
                name="ML Training Pipeline",
                description="Nightly retraining jobs for fiction-retail models.",
                env="PROD",
            ),
        )
    )

    # 2. The training job, and which tables it consumes.
    emitter.emit(
        MetadataChangeProposalWrapper(
            entityUrn=job_urn,
            aspect=DataJobInfoClass(name=job_id, type="COMMAND", flowUrn=flow_urn),
        )
    )
    emitter.emit(
        MetadataChangeProposalWrapper(
            entityUrn=job_urn,
            aspect=DataJobInputOutputClass(inputDatasets=inputs, outputDatasets=[]),
        )
    )

    # 3. The model, linked back to the job that trains it.
    emitter.emit(
        MetadataChangeProposalWrapper(
            entityUrn=model_urn,
            aspect=MLModelPropertiesClass(
                name=model_id,
                description=description,
                type="regression",
                trainingJobs=[job_urn],
                customProperties={"owner_team": "ML Platform", "sla": "daily batch"},
            ),
        )
    )

    print(f"  {model_id}  <- {job_id}  <- {', '.join(tables)}")


def main():
    dry_run = "--dry-run" in sys.argv
    emitter = None if dry_run else DatahubRestEmitter(gms_server=DATAHUB_SERVER)

    print(f"Registering {len(ML_MODELS)} ML models and their training jobs")
    for model_id, (description, tables) in ML_MODELS.items():
        emit_model(emitter, model_id, description, tables, dry_run)

    if dry_run:
        print("\nDry run — nothing emitted.")
    else:
        print(
            "\nDone. Dataset -> training job -> model lineage is now in DataHub.\n"
            "Model Guardian can resolve downstream models from any of these tables."
        )


if __name__ == "__main__":
    main()
