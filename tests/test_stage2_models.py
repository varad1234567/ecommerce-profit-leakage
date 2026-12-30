import json
from pathlib import Path
import joblib
import numpy as np
import pandas as pd

from ai.anomaly import build_drivers
from ai.features import FEATURE_COLUMNS, load_order_lines

ROOT = Path(__file__).resolve().parents[1]


def test_model_artifact_sidecar_and_unseen_category_score():
    artifact = ROOT / "models" / "risk_model.joblib"
    meta = json.loads((ROOT / "models" / "risk_model.meta.json").read_text(encoding="utf-8"))
    model = joblib.load(artifact)
    lines = load_order_lines()
    sample = lines.iloc[[0]].copy()
    sample["discount_pct"] = sample["discount_amount"] / sample["gross_sales"].where(sample["gross_sales"] != 0, 1)
    sample["month"] = pd.to_datetime(sample["order_date"]).dt.month
    sample["category"] = "Unseen Category"
    probabilities = model.predict_proba(sample[FEATURE_COLUMNS])[:, 1]
    assert meta["feature_columns"] == FEATURE_COLUMNS
    assert np.isfinite(probabilities).all()
    assert ((probabilities >= 0) & (probabilities <= 1)).all()


def test_metrics_are_finite_and_shuffled_auc_is_chance():
    metrics = json.loads((ROOT / "logs" / "ml_metrics.json").read_text(encoding="utf-8"))
    assert 0.45 <= metrics["line_classifier"]["shuffled_label_test_roc_auc"] <= 0.55
    assert metrics["anomaly_detector"]["contamination"] == 0.01
    assert metrics["anomaly_detector"]["min_orders_per_sku_day"] == 2

    def walk(value):
        if isinstance(value, dict):
            for child in value.values(): walk(child)
        elif isinstance(value, list):
            for child in value: walk(child)
        elif isinstance(value, (int, float)):
            assert np.isfinite(value)
    walk(metrics)


def test_feature_correlation_diagnostic_and_anomaly_drivers_have_actual_baselines():
    metrics = json.loads((ROOT / "logs" / "ml_metrics.json").read_text(encoding="utf-8"))
    assert metrics["line_classifier"]["feature_target_correlation_max_abs"] <= 0.99
    sample = {"discount_pct": 0.4123, "discount_pct_baseline_median": 0.08, "discount_pct_robust_z": 8.5,
              "shipping_to_revenue_ratio": 0.02, "shipping_to_revenue_ratio_baseline_median": 0.01,
              "shipping_to_revenue_ratio_robust_z": 3.0, "trailing_7d_return_rate": 0.1,
              "trailing_7d_return_rate_baseline_median": 0.04, "trailing_7d_return_rate_robust_z": 2.0,
              "net_margin_pct": 0.1, "net_margin_pct_baseline_median": 0.2, "net_margin_pct_robust_z": -1.0,
              "units_sold": 3, "units_sold_baseline_median": 2, "units_sold_robust_z": 1.0}
    drivers = build_drivers(sample, top_n=3)
    assert "41.2%" in drivers[0]["text"]
    assert "8.0%" in drivers[0]["text"]
    assert drivers[0]["actual"] == 0.4123
