"""Reproducible Stage 2 trainer: SKU-day anomaly detector, line classifiers, and artifacts."""
from __future__ import annotations

import json
import math
import platform
import sqlite3
from pathlib import Path
import joblib
import numpy as np
import pandas as pd
import sklearn

from .anomaly import score_sku_days
from .classifier import CATEGORICAL_COLUMNS, NUMERIC_COLUMNS, SEED, train_classifiers
from .features import (CONTAMINATION, FEATURE_COLUMNS, MIN_ORDERS_PER_SKU_DAY,
                       RAW_ANOMALY_FEATURES, build_order_line_features, build_sku_day_features, load_order_lines)

ROOT = Path(__file__).resolve().parents[1]
MODEL_VERSION = "loss_line_risk_v1"


def _assert_finite(value, path: str = "root") -> None:
    if isinstance(value, dict):
        for key, child in value.items(): _assert_finite(child, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value): _assert_finite(child, f"{path}[{index}]")
    elif isinstance(value, (float, np.floating)) and not math.isfinite(float(value)):
        raise ValueError(f"non-finite metric at {path}")


def main() -> dict:
    models_dir = ROOT / "models"
    logs_dir = ROOT / "logs"
    models_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    # Load once for line-level classifier and attribution; both feature tables derive from the same view.
    lines = load_order_lines()
    sku_days, order_lines = build_sku_day_features(lines), build_order_line_features(lines)
    anomalies, anomaly_metrics = score_sku_days(sku_days, order_lines)
    winner, classifier_metrics = train_classifiers(order_lines)

    artifact = models_dir / "risk_model.joblib"
    tmp_artifact = models_dir / "risk_model.joblib.tmp"
    joblib.dump(winner, tmp_artifact, compress=3)
    tmp_artifact.replace(artifact)
    libraries = {"python": platform.python_version(), "pandas": pd.__version__, "numpy": np.__version__,
                 "scikit_learn": sklearn.__version__, "joblib": joblib.__version__}
    sidecar = {
        "feature_columns": FEATURE_COLUMNS,
        "categorical_columns": CATEGORICAL_COLUMNS,
        "numeric_columns": NUMERIC_COLUMNS,
        "decision_threshold": classifier_metrics["winner_threshold_selected_on_validation"],
        "split_dates": classifier_metrics["split_dates"],
        "library_versions": libraries,
        "seed": SEED,
        "model_version": MODEL_VERSION,
        "classifier": classifier_metrics["winner"],
    }
    (models_dir / "risk_model.meta.json").write_text(json.dumps(sidecar, indent=2, allow_nan=False), encoding="utf-8")
    metrics = {
        "seed": SEED,
        "config_constants": {"min_orders_per_sku_day": MIN_ORDERS_PER_SKU_DAY, "contamination": CONTAMINATION,
                             "robust_z_epsilon": 1e-6, "prior_calendar_days": 28,
                             "cold_start_min_prior_active_days": 7, "train_months": 18,
                             "validation_months": 3, "test_months": 3},
        "feature_tables": {"sku_day_rows_including_zero_activity_grid": int(len(sku_days)),
                           "order_line_rows": int(len(order_lines)), "classifier_feature_columns": FEATURE_COLUMNS,
                           "anomaly_raw_features": RAW_ANOMALY_FEATURES,
                           "return_date_attribution": "order_date; returns are joined to their sale line and counted on the sale order date"},
        "anomaly_detector": anomaly_metrics,
        "line_classifier": classifier_metrics,
        "artifacts": {"model": str(artifact.relative_to(ROOT)), "metadata": "models/risk_model.meta.json"},
        "library_versions": libraries,
        "db_engine": "sqlite",
    }
    _assert_finite(metrics)
    metrics_path = logs_dir / "ml_metrics.json"
    metrics_path.write_text(json.dumps(metrics, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps({"artifact": str(artifact), "metadata": str(models_dir / "risk_model.meta.json"),
                      "winner": classifier_metrics["winner"],
                      "test_metrics": classifier_metrics["models"][classifier_metrics["winner"]]["test"],
                      "shuffled_label_test_roc_auc": classifier_metrics["shuffled_label_test_roc_auc"],
                      "detector_flagged": anomaly_metrics["flagged_rows"],
                      "detector_vs_baseline": {"detector": anomaly_metrics["detector"], "baseline": anomaly_metrics["lowest_margin_baseline"]},
                      "cold_start_excluded": anomaly_metrics["excluded_cold_start_rows"],
                      "metrics_path": str(metrics_path)}, indent=2, allow_nan=False))
    return metrics


if __name__ == "__main__":
    main()
