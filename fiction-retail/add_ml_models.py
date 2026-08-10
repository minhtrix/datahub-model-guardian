#!/usr/bin/env python3
"""
Register the ML layer for fiction-retail in DataHub: feature tables with
column-level lineage, the training jobs, and the models themselves.

Run AFTER ingestion and lineage (from the repository root):
    datahub ingest -c fiction-retail/ingest.yaml
    python fiction-retail/add_metadata.py
    python fiction-retail/add_lineage.py
    python fiction-retail/add_ml_models.py

Supports: --dry-run

The shape being modelled
------------------------
    customers.email                     (schemaField)
        |  fineGrainedLineage, transform "SPLIT(email,'@')[1]"
        v
    customer_ltv_features.email_domain  (schemaField)
        |
    customer_ltv_features  --Consumes-->  train_customer_ltv_model  (dataJob)
                                                |  TrainedBy
                                                v
                                          customer_ltv_model        (mlModel)

Column-level lineage is the point. Table-level lineage only supports "some
model downstream is affected"; the fine-grained edges let the guard say which
*feature* dies with the column, which is the thing an ML engineer acts on.

DataHub does not accept `upstreamLineage` on an mlModel entity (GMS answers
422), hence the training job in the middle.
"""

import sys
from pathlib import Path

import datahub.emitter.mce_builder as builder
from datahub.emitter.mcp import MetadataChangeProposalWrapper
from datahub.emitter.rest_emitter import DatahubRestEmitter
from datahub.metadata.schema_classes import (
    AuditStampClass,
    DataFlowInfoClass,
    DataJobInfoClass,
    DataJobInputOutputClass,
    DatasetLineageTypeClass,
    FineGrainedLineageClass,
    FineGrainedLineageDownstreamTypeClass,
    FineGrainedLineageUpstreamTypeClass,
    MLModelPropertiesClass,
    NumberTypeClass,
    OtherSchemaClass,
    SchemaFieldClass,
    SchemaFieldDataTypeClass,
    SchemaMetadataClass,
    StringTypeClass,
    UpstreamClass,
    UpstreamLineageClass,
)

DATAHUB_SERVER = "http://localhost:8080"
SOURCE_PLATFORM = "sqlite"
FEATURE_PLATFORM = "feast"
INSTANCE = "fiction-retail"
ORCHESTRATOR = "airflow"
FLOW_ID = "ml_training_pipeline"
MODEL_PLATFORM = "mlflow"

# The LTV feature list is NOT written here. It is read from the module the
# training pipeline itself imports, so the lineage published to DataHub cannot
# describe features the pipeline does not compute. Hand-maintaining the two
# side by side is how catalogs drift into fiction.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ml.features import FEATURE_SPECS  # noqa: E402

LTV_FEATURES = {
    spec.name: (
        spec.source_table,
        spec.source_column,
        spec.transform,
        "number" if spec.kind == "numeric" else "string",
    )
    for spec in FEATURE_SPECS.values()
}

# demand_forecast_model has no trained artifact; these features are metadata
# only, kept so the guard has a second, weaker-evidence model to reason about.
FORECAST_FEATURES = {
    "sku_category": ("products", "category", "LOWER(category)", "string"),
    "unit_price": ("products", "price", "price", "number"),
    "stock_on_hand": ("inventory", "quantity_on_hand", "quantity_on_hand", "number"),
    "reorder_point": ("inventory", "reorder_threshold", "reorder_threshold", "number"),
    "weekly_units": ("order_items", "quantity", "SUM(quantity) GROUP BY product_id, week", "number"),
}

MODELS = {
    "customer_ltv_model": (
        "Predicts 12-month customer lifetime value.",
        "customer_ltv_features",
        LTV_FEATURES,
    ),
    "demand_forecast_model": (
        "Forecasts per-SKU weekly demand for warehouse replenishment.",
        "demand_forecast_features",
        FORECAST_FEATURES,
    ),
}


def source_urn(table: str) -> str:
    # Must match what the sqlalchemy source emits: <instance>.<schema>.<table>
    return builder.make_dataset_urn(SOURCE_PLATFORM, f"{INSTANCE}.main.{table}", "PROD")


def feature_urn(table: str) -> str:
    return builder.make_dataset_urn(FEATURE_PLATFORM, f"{INSTANCE}.{table}", "PROD")


def field_urn(dataset: str, column: str) -> str:
    return builder.make_schema_field_urn(dataset, column)


def emit_feature_table(emitter, name: str, features: dict) -> None:
    """Feature table schema plus column-level lineage back to the raw tables."""
    urn = feature_urn(name)
    stamp = AuditStampClass(time=0, actor="urn:li:corpuser:datahub")

    fields = [
        SchemaFieldClass(
            fieldPath=feat,
            type=SchemaFieldDataTypeClass(
                type=NumberTypeClass() if kind == "number" else StringTypeClass()
            ),
            nativeDataType="DOUBLE" if kind == "number" else "VARCHAR",
            description=f"Derived from {table}.{column} via {transform}",
        )
        for feat, (table, column, transform, kind) in features.items()
    ]
    emitter.emit(
        MetadataChangeProposalWrapper(
            entityUrn=urn,
            aspect=SchemaMetadataClass(
                schemaName=name,
                platform=builder.make_data_platform_urn(FEATURE_PLATFORM),
                version=0,
                hash="",
                platformSchema=OtherSchemaClass(rawSchema=""),
                fields=fields,
                created=stamp,
                lastModified=stamp,
            ),
        )
    )

    upstream_tables = sorted({table for table, _, _, _ in features.values()})
    fine_grained = [
        FineGrainedLineageClass(
            upstreamType=FineGrainedLineageUpstreamTypeClass.FIELD_SET,
            downstreamType=FineGrainedLineageDownstreamTypeClass.FIELD,
            upstreams=[field_urn(source_urn(table), column)],
            downstreams=[field_urn(urn, feat)],
            transformOperation=transform,
            confidenceScore=1.0,
        )
        for feat, (table, column, transform, _) in features.items()
    ]
    emitter.emit(
        MetadataChangeProposalWrapper(
            entityUrn=urn,
            aspect=UpstreamLineageClass(
                upstreams=[
                    UpstreamClass(dataset=source_urn(t), type=DatasetLineageTypeClass.TRANSFORMED)
                    for t in upstream_tables
                ],
                fineGrainedLineages=fine_grained,
            ),
        )
    )


def existing_model_measurements(model_urn: str):
    """Metrics and hyperparameters already published for this model.

    mlModelProperties is a replace-style aspect. Re-running this script used to
    silently delete everything ml/train.py had measured, so re-seeding the graph
    quietly turned a model card with real numbers back into an empty shell.
    Carrying them over keeps re-runs idempotent instead of destructive.
    """
    try:
        from datahub.ingestion.graph.client import DataHubGraph, DataHubGraphConfig
        from datahub.metadata.schema_classes import MLModelPropertiesClass

        graph = DataHubGraph(config=DataHubGraphConfig(server=DATAHUB_SERVER))
        props = graph.get_aspect(entity_urn=model_urn, aspect_type=MLModelPropertiesClass)
    except Exception:
        return None, None, {}

    if not props:
        return None, None, {}
    keep = {
        k: v for k, v in (props.customProperties or {}).items()
        if k in {"framework", "training_rows", "feature_window_end", "label_window", "artifact"}
    }
    return getattr(props, "trainingMetrics", None), getattr(props, "hyperParams", None), keep


def emit_model(emitter, model_id: str, description: str, feature_table: str) -> None:
    job_id = f"train_{model_id}"
    flow_urn = builder.make_data_flow_urn(ORCHESTRATOR, FLOW_ID, "PROD")
    job_urn = builder.make_data_job_urn(ORCHESTRATOR, FLOW_ID, job_id, "PROD")
    model_urn = builder.make_ml_model_urn(MODEL_PLATFORM, model_id, "PROD")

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
    emitter.emit(
        MetadataChangeProposalWrapper(
            entityUrn=job_urn,
            aspect=DataJobInfoClass(name=job_id, type="COMMAND", flowUrn=flow_urn),
        )
    )
    emitter.emit(
        MetadataChangeProposalWrapper(
            entityUrn=job_urn,
            aspect=DataJobInputOutputClass(
                inputDatasets=[feature_urn(feature_table)], outputDatasets=[]
            ),
        )
    )
    # Preserve anything a training run already measured.
    metrics, hyperparams, measured_props = existing_model_measurements(model_urn)
    if metrics:
        print(f"    keeping {len(metrics)} published metric(s) from the last training run")

    emitter.emit(
        MetadataChangeProposalWrapper(
            entityUrn=model_urn,
            aspect=MLModelPropertiesClass(
                name=model_id,
                description=description,
                type="regression",
                trainingJobs=[job_urn],
                trainingMetrics=metrics,
                hyperParams=hyperparams,
                customProperties={
                    "owner_team": "ML Platform",
                    "sla": "daily batch",
                    **measured_props,
                },
            ),
        )
    )


def main():
    dry_run = "--dry-run" in sys.argv
    emitter = None if dry_run else DatahubRestEmitter(gms_server=DATAHUB_SERVER)

    for model_id, (description, feature_table, features) in MODELS.items():
        print(f"{model_id}")
        print(f"  feature table {feature_table} ({len(features)} features)")
        for feat, (table, column, _, _) in features.items():
            print(f"    {table}.{column:<18} -> {feat}")
        if dry_run:
            continue
        emit_feature_table(emitter, feature_table, features)
        emit_model(emitter, model_id, description, feature_table)

    if dry_run:
        print("\nDry run - nothing emitted.")
    else:
        print("\nColumn-level lineage is in DataHub. Model Guardian can now name")
        print("the individual features a dropped column would destroy.")


if __name__ == "__main__":
    main()
