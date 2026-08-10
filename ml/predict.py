#!/usr/bin/env python3
"""
Score customers with the trained customer_ltv_model.

    python -m ml.predict                      # score 10 customers
    python -m ml.predict --drop-column email  # score as if `email` were gone

The second form is the point. It runs the real inference pipeline against a
`customers` table with the column removed — exactly the state the pull request
would have created — and the job dies with MissingSourceColumn before producing
a single prediction.

That is what Model Guardian is protecting against, demonstrated rather than
asserted: not a subtle accuracy regression, a batch job that stops running.
"""

import argparse
import sys
from pathlib import Path

import joblib

from .dataset import load_training_frame
from .features import LABEL, MissingSourceColumn, build_features

ARTIFACT = Path(__file__).resolve().parent / "artifacts" / "customer_ltv_model.joblib"


def main() -> int:
    parser = argparse.ArgumentParser(description="Score customers with customer_ltv_model")
    parser.add_argument(
        "--drop-column", action="append", default=[],
        help="simulate a merged schema change by omitting this customers column",
    )
    parser.add_argument("--limit", type=int, default=10, help="how many customers to show")
    args = parser.parse_args()

    if not ARTIFACT.exists():
        print(f"No model artifact at {ARTIFACT}. Run: python -m ml.train", file=sys.stderr)
        return 2

    pipeline = joblib.load(ARTIFACT)
    print(f"Loaded {ARTIFACT.name}")

    if args.drop_column:
        print(f"Simulating schema change: customers without {', '.join(args.drop_column)}")

    frame = load_training_frame(drop_columns=args.drop_column)

    try:
        X = build_features(frame)
    except MissingSourceColumn as e:
        print(file=sys.stderr)
        print("INFERENCE FAILED", file=sys.stderr)
        print(f"  {type(e).__name__}: {e.args[0]}", file=sys.stderr)
        print(file=sys.stderr)
        print("  The batch produced no predictions. Every downstream consumer of",
              file=sys.stderr)
        print("  customer_ltv_model gets stale scores until this is fixed.", file=sys.stderr)
        return 1

    predictions = pipeline.predict(X)
    print(f"Scored {len(predictions):,} customers\n")
    print(f"  {'customer_id':<14}{'predicted':>12}{'actual':>12}")
    for i in range(min(args.limit, len(X))):
        print(f"  {frame['customer_id'].iloc[i]:<14}"
              f"{predictions[i]:>12,.2f}{frame[LABEL].iloc[i]:>12,.2f}")

    print(f"\n  mean predicted {predictions.mean():,.2f}"
          f"   mean actual {frame[LABEL].mean():,.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
