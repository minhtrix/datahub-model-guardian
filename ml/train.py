#!/usr/bin/env python3
"""
Train customer_ltv_model and publish its real metrics to DataHub.

    python -m ml.train              # train, save artifact, emit to DataHub
    python -m ml.train --no-emit    # train and save only

Predicts each customer's spend in the four months after the feature window,
from their behaviour up to it. The split is temporal by construction: features
never see an order from the label period.

The metrics written to DataHub are the ones this run measured. Nothing about
the model card is typed by hand — if the model gets worse, the catalog says so.
"""

import argparse
import json
import sys
import time
from pathlib import Path

import joblib

from .dataset import load_training_frame
from .features import (
    CATEGORICAL_FEATURES,
    FEATURE_WINDOW_END,
    LABEL,
    LABEL_WINDOW_END,
    LABEL_WINDOW_START,
    NUMERIC_FEATURES,
    build_features,
)

ARTIFACT_DIR = Path(__file__).resolve().parent / "artifacts"
ARTIFACT = ARTIFACT_DIR / "customer_ltv_model.joblib"
METRICS_FILE = ARTIFACT_DIR / "metrics.json"

DATAHUB_SERVER = "http://localhost:8080"
MODEL_URN_ID = "customer_ltv_model"

HYPERPARAMS = {
    "max_iter": 300,
    "learning_rate": 0.06,
    "max_depth": 6,
    "min_samples_leaf": 40,
    "l2_regularization": 1.0,
    "random_state": 42,
}
TEST_SIZE = 0.2


def build_pipeline():
    from sklearn.compose import ColumnTransformer
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import OneHotEncoder

    encoder = ColumnTransformer(
        transformers=[
            ("categorical", OneHotEncoder(handle_unknown="ignore"), CATEGORICAL_FEATURES),
            ("numeric", "passthrough", NUMERIC_FEATURES),
        ]
    )
    return Pipeline([
        ("encode", encoder),
        ("model", HistGradientBoostingRegressor(**HYPERPARAMS)),
    ])


def evaluate(pipeline, X_test, y_test) -> dict:
    from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

    predictions = pipeline.predict(X_test)
    mse = mean_squared_error(y_test, predictions)
    return {
        "mae": float(mean_absolute_error(y_test, predictions)),
        "rmse": float(mse ** 0.5),
        "r2": float(r2_score(y_test, predictions)),
    }


def permutation_importances(pipeline, X_test, y_test) -> dict:
    """How much test R² degrades when each feature is shuffled.

    Reported honestly, including features that turn out not to matter — a
    model card that overstates a feature is worse than none.
    """
    from sklearn.inspection import permutation_importance

    result = permutation_importance(
        pipeline, X_test, y_test, n_repeats=5, random_state=42, scoring="r2"
    )
    return {
        column: float(mean)
        for column, mean in zip(X_test.columns, result.importances_mean)
    }


def emit_to_datahub(metrics: dict, importances: dict, rows: int) -> None:
    """Write the measured metrics onto the mlModel entity."""
    import datahub.emitter.mce_builder as builder
    from datahub.emitter.mcp import MetadataChangeProposalWrapper
    from datahub.emitter.rest_emitter import DatahubRestEmitter
    from datahub.metadata.schema_classes import (
        MLHyperParamClass,
        MLMetricClass,
        MLModelPropertiesClass,
    )

    emitter = DatahubRestEmitter(gms_server=DATAHUB_SERVER)
    model_urn = builder.make_ml_model_urn("mlflow", MODEL_URN_ID, "PROD")
    job_urn = builder.make_data_job_urn(
        "airflow", "ml_training_pipeline", f"train_{MODEL_URN_ID}", "PROD"
    )

    training_metrics = [
        MLMetricClass(name=name, value=f"{value:.4f}", description=description)
        for name, value, description in [
            ("mae", metrics["mae"], "Mean absolute error on held-out customers, in currency units"),
            ("rmse", metrics["rmse"], "Root mean squared error on held-out customers"),
            ("r2", metrics["r2"], "Coefficient of determination on held-out customers"),
        ]
    ] + [
        MLMetricClass(
            name=f"importance/{feature}",
            value=f"{score:.4f}",
            description="Drop in test R² when this feature is shuffled",
        )
        for feature, score in sorted(importances.items(), key=lambda kv: -kv[1])
    ]

    emitter.emit(
        MetadataChangeProposalWrapper(
            entityUrn=model_urn,
            aspect=MLModelPropertiesClass(
                name=MODEL_URN_ID,
                description=(
                    "Predicts customer spend in the 4 months after the feature window. "
                    "HistGradientBoostingRegressor over 6 features derived from "
                    "customers, orders and order_items. Metrics below are measured, "
                    "not declared."
                ),
                type="regression",
                trainingJobs=[job_urn],
                trainingMetrics=training_metrics,
                hyperParams=[
                    MLHyperParamClass(name=k, value=str(v)) for k, v in HYPERPARAMS.items()
                ],
                customProperties={
                    "owner_team": "ML Platform",
                    "sla": "daily batch",
                    "framework": "scikit-learn",
                    "training_rows": str(rows),
                    "feature_window_end": f"{FEATURE_WINDOW_END:%Y-%m-%d}",
                    "label_window": f"{LABEL_WINDOW_START:%Y-%m-%d}..{LABEL_WINDOW_END:%Y-%m-%d}",
                    "artifact": ARTIFACT.name,
                },
            ),
        )
    )
    print(f"  metrics published to {model_urn}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Train customer_ltv_model")
    parser.add_argument("--no-emit", action="store_true", help="skip writing to DataHub")
    args = parser.parse_args()

    from sklearn.model_selection import train_test_split

    print("Loading training frame...")
    frame = load_training_frame()
    X = build_features(frame)
    y = frame[LABEL]
    print(f"  {len(X):,} customers, {len(X.columns)} features")
    print(f"  features from orders up to {FEATURE_WINDOW_END:%Y-%m-%d}, "
          f"label = spend {LABEL_WINDOW_START:%Y-%m-%d}..{LABEL_WINDOW_END:%Y-%m-%d}")

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=TEST_SIZE, random_state=42
    )

    print("Training...")
    started = time.time()
    pipeline = build_pipeline()
    pipeline.fit(X_train, y_train)
    print(f"  fit in {time.time() - started:.1f}s on {len(X_train):,} rows")

    metrics = evaluate(pipeline, X_test, y_test)
    print(f"  MAE {metrics['mae']:.2f}   RMSE {metrics['rmse']:.2f}   R2 {metrics['r2']:.4f}")

    importances = permutation_importances(pipeline, X_test, y_test)
    print("  permutation importance (drop in R2 when shuffled):")
    for feature, score in sorted(importances.items(), key=lambda kv: -kv[1]):
        print(f"    {feature:<18} {score:+.4f}")

    ARTIFACT_DIR.mkdir(exist_ok=True)
    joblib.dump(pipeline, ARTIFACT)
    METRICS_FILE.write_text(
        json.dumps({"metrics": metrics, "importances": importances,
                    "rows": len(X), "hyperparams": HYPERPARAMS}, indent=2),
        encoding="utf-8",
    )
    print(f"  saved {ARTIFACT.relative_to(ARTIFACT.parents[2])} "
          f"({ARTIFACT.stat().st_size / 1024:.0f} KB)")

    if not args.no_emit:
        try:
            emit_to_datahub(metrics, importances, len(X))
        except Exception as e:
            print(f"  could not reach DataHub ({type(e).__name__}); artifact is still saved")
            return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
