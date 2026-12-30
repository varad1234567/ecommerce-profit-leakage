import numpy as np
import pandas as pd

from ai.features import FEATURE_COLUMNS, FORBIDDEN_COLUMNS, add_robust_baselines, build_order_line_features


def test_canonical_features_exclude_forbidden_columns():
    assert set(FEATURE_COLUMNS).isdisjoint(FORBIDDEN_COLUMNS)
    assert FEATURE_COLUMNS == ["category", "region", "customer_segment", "quantity", "unit_price",
                               "discount_pct", "gross_sales", "month", "is_first_order"]


def test_discount_ratio_is_safe_for_zero_gross_sales():
    frame = pd.DataFrame([{"order_id": "o1", "order_date": "2025-01-01", "category": "Home", "region": "West",
                           "customer_segment": "Core", "quantity": 1, "unit_price": 0, "gross_sales": 0,
                           "discount_amount": 0, "net_profit": 0, "is_first_order": 1}])
    built = build_order_line_features(frame)
    assert built.loc[0, "discount_pct"] == 0.0
    assert built.loc[0, "month"] == 1


def test_robust_baseline_excludes_current_spike_day():
    rows = []
    for day in range(30):
        value = 10_000.0 if day == 28 else float(day + 1)
        rows.append({"sku": "SKU-X", "order_date": pd.Timestamp("2025-01-01") + pd.Timedelta(day, unit="D"),
                     "order_count": 1, "discount_pct": value, "shipping_to_revenue_ratio": value,
                     "trailing_7d_return_rate": value, "net_margin_pct": value, "units_sold": value})
    out = add_robust_baselines(pd.DataFrame(rows))
    # At index 28 the trailing window consists of days 0..27 (1..28), not the 10,000 spike.
    assert out.loc[28, "discount_pct_baseline_median"] == 14.5
    assert out.loc[28, "prior_active_days_28"] == 28
    assert out.loc[0, "discount_pct_baseline_median"] != out.loc[0, "discount_pct_baseline_median"]
