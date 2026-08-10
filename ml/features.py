"""
The feature contract for customer_ltv_model.

This module is the single source of truth for two things that must never
disagree:

  * what the training pipeline actually computes (ml/train.py)
  * what DataHub is told about column-level lineage (add_ml_models.py)

Hand-writing lineage next to a pipeline is how catalogs end up lying. Here the
lineage is *generated from the same spec the pipeline runs*, which is how real
tooling (dbt, Spark listeners) does it — the metadata is a by-product of the
job, not a description someone remembered to update.

Consequence for the guard: when Model Guardian says dropping `customers.email`
destroys the feature `email_domain`, that is not a stored annotation. It traces
back to the line below that computes it.
"""

from dataclasses import dataclass
from datetime import date
from typing import Callable, Dict, Optional

# Orders up to this date build the features; spend after it is the label.
# Splitting on time rather than at random is what makes this a forecast instead
# of a lookup — a random split would leak future purchases into training.
FEATURE_WINDOW_END = date(2023, 12, 31)
LABEL_WINDOW_START = date(2024, 1, 1)
LABEL_WINDOW_END = date(2024, 4, 30)

LABEL = "future_spend_180d"


@dataclass(frozen=True)
class FeatureSpec:
    """One model input and the column it is derived from."""

    name: str
    source_table: str
    source_column: str
    # Human-readable transform, published to DataHub as transformOperation.
    transform: str
    kind: str  # "numeric" | "categorical"
    # None when the SQL query already produces the value under `name`.
    derive: Optional[Callable] = None


def _email_domain(value) -> str:
    """Everything after the @. Unparseable addresses become 'unknown'."""
    if not isinstance(value, str) or "@" not in value:
        return "unknown"
    return value.rsplit("@", 1)[1].lower()


def _tenure_days(value) -> float:
    """Days between signup and the end of the feature window."""
    from datetime import datetime

    if not isinstance(value, str):
        return 0.0
    try:
        signed_up = datetime.strptime(value[:10], "%Y-%m-%d").date()
    except ValueError:
        return 0.0
    return float((FEATURE_WINDOW_END - signed_up).days)


def _upper(value) -> str:
    return str(value).upper() if value is not None else "UNKNOWN"


FEATURE_SPECS: Dict[str, FeatureSpec] = {
    "email_domain": FeatureSpec(
        name="email_domain",
        source_table="customers",
        source_column="email",
        transform="SPLIT(email, '@')[1]",
        kind="categorical",
        derive=_email_domain,
    ),
    "tenure_days": FeatureSpec(
        name="tenure_days",
        source_table="customers",
        source_column="signup_date",
        transform="DATEDIFF(CURRENT_DATE, signup_date)",
        kind="numeric",
        derive=_tenure_days,
    ),
    "home_country": FeatureSpec(
        name="home_country",
        source_table="customers",
        source_column="country",
        transform="UPPER(country)",
        kind="categorical",
        derive=_upper,
    ),
    "order_count": FeatureSpec(
        name="order_count",
        source_table="orders",
        source_column="order_id",
        transform="COUNT(order_id) GROUP BY customer_id",
        kind="numeric",
    ),
    "lifetime_spend": FeatureSpec(
        name="lifetime_spend",
        source_table="orders",
        source_column="total_amount",
        transform="SUM(total_amount) GROUP BY customer_id",
        kind="numeric",
    ),
    "avg_basket_value": FeatureSpec(
        name="avg_basket_value",
        source_table="order_items",
        source_column="unit_price",
        transform="AVG(unit_price * quantity)",
        kind="numeric",
    ),
}

NUMERIC_FEATURES = [s.name for s in FEATURE_SPECS.values() if s.kind == "numeric"]
CATEGORICAL_FEATURES = [s.name for s in FEATURE_SPECS.values() if s.kind == "categorical"]

# Raw columns the feature builder reads. Dropping any of these breaks the
# pipeline, which is exactly what Model Guardian warns about.
REQUIRED_COLUMNS = {
    spec.source_table: sorted(
        {s.source_column for s in FEATURE_SPECS.values() if s.source_table == spec.source_table}
    )
    for spec in FEATURE_SPECS.values()
}


class MissingSourceColumn(KeyError):
    """A column the feature pipeline needs is not in the input.

    Raised loudly on purpose: silently imputing a dropped column would let a
    schema change degrade a model's accuracy without anything failing, which is
    the failure mode this whole project exists to prevent.
    """


def build_features(frame):
    """Turn the raw joined query result into the model's input frame.

    Args:
        frame: pandas DataFrame with the raw source columns.

    Returns:
        pandas DataFrame with exactly FEATURE_SPECS as columns.

    Raises:
        MissingSourceColumn: if a required source column is absent.
    """
    out = {}
    for spec in FEATURE_SPECS.values():
        if spec.derive is None:
            column = spec.name
            if column not in frame.columns:
                raise MissingSourceColumn(
                    f"feature '{spec.name}' needs the aggregate '{column}' "
                    f"derived from {spec.source_table}.{spec.source_column}"
                )
            out[spec.name] = frame[column]
        else:
            column = spec.source_column
            if column not in frame.columns:
                raise MissingSourceColumn(
                    f"feature '{spec.name}' is computed as {spec.transform} from "
                    f"{spec.source_table}.{spec.source_column}, which is not present"
                )
            out[spec.name] = frame[column].map(spec.derive)

    import pandas as pd

    return pd.DataFrame(out)
