"""
Pull the raw training frame for customer_ltv_model out of the SQLite database.

Kept separate from feature construction so the same query can be reused for
scoring, and so a dropped column surfaces as a missing DataFrame column rather
than a SQL error nobody can interpret.
"""

import sqlite3
from pathlib import Path
from typing import Optional

from .features import (
    FEATURE_WINDOW_END,
    LABEL,
    LABEL_WINDOW_END,
    LABEL_WINDOW_START,
)

DB_PATH = Path(__file__).resolve().parents[1] / "fiction-retail" / "fiction-retail.db"

# Aggregates are computed only over orders inside the feature window, so the
# label period stays unseen.
QUERY = f"""
WITH feature_orders AS (
    SELECT * FROM orders WHERE order_date <= '{FEATURE_WINDOW_END:%Y-%m-%d}'
),
per_customer AS (
    SELECT customer_id,
           COUNT(order_id)    AS order_count,
           SUM(total_amount)  AS lifetime_spend
    FROM feature_orders
    GROUP BY customer_id
),
basket AS (
    SELECT o.customer_id,
           AVG(oi.unit_price * oi.quantity) AS avg_basket_value
    FROM feature_orders o
    JOIN order_items oi ON oi.order_id = o.order_id
    GROUP BY o.customer_id
),
future AS (
    SELECT customer_id, SUM(total_amount) AS {LABEL}
    FROM orders
    WHERE order_date BETWEEN '{LABEL_WINDOW_START:%Y-%m-%d}' AND '{LABEL_WINDOW_END:%Y-%m-%d}'
    GROUP BY customer_id
)
SELECT {{customer_columns}},
       p.order_count,
       p.lifetime_spend,
       COALESCE(b.avg_basket_value, 0.0) AS avg_basket_value,
       COALESCE(f.{LABEL}, 0.0)          AS {LABEL}
FROM customers c
JOIN per_customer p ON p.customer_id = c.customer_id
LEFT JOIN basket   b ON b.customer_id = c.customer_id
LEFT JOIN future   f ON f.customer_id = c.customer_id
"""

# Raw customer columns the feature builder consumes.
CUSTOMER_COLUMNS = ["customer_id", "email", "signup_date", "country"]


def load_training_frame(db_path: Optional[Path] = None, drop_columns=()):
    """Load the joined training frame.

    Args:
        db_path: SQLite file. Defaults to the bundled fiction-retail database.
        drop_columns: customer columns to omit, simulating a schema change that
            has already been merged. Used to demonstrate what the guard prevents.

    Returns:
        pandas DataFrame with the raw source columns plus the label.
    """
    import pandas as pd

    columns = [c for c in CUSTOMER_COLUMNS if c not in set(drop_columns)]
    sql = QUERY.format(customer_columns=", ".join(f"c.{c}" for c in columns))

    with sqlite3.connect(db_path or DB_PATH) as conn:
        return pd.read_sql_query(sql, conn)
