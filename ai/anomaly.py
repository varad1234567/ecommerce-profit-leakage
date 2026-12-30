"""SKU-day IsolationForest detector, prior-only robust drivers, and planted-event evaluation."""
from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from .features import CONTAMINATION, MIN_ORDERS_PER_SKU_DAY, RAW_ANOMALY_FEATURES

ROOT = Path(__file__).resolve().parents[1]
SEED = 42
MODEL_VERSION = "isolation_forest_robust_z_v1"
DRIVER_NAMES = {
    "discount_pct": "discount",
    "shipping_to_revenue_ratio": "shipping to revenue",
    "trailing_7d_return_rate": "7-day return rate",
    "net_margin_pct": "net margin",
    "units_sold": "units sold",
}


def robust_z_columns() -> list[str]:
    return [f"{feature}_robust_z" for feature in RAW_ANOMALY_FEATURES]


def build_drivers(row: pd.Series | dict, top_n: int = 3) -> list[dict]:
    ranked = []
    for feature in RAW_ANOMALY_FEATURES:
        z = row.get(f"{feature}_robust_z")
        baseline = row.get(f"{feature}_baseline_median")
        actual = row.get(feature)
        if pd.isna(z) or pd.isna(baseline) or pd.isna(actual):
            continue
        ranked.append((abs(float(z)), feature, float(actual), float(baseline), float(z)))
    ranked.sort(key=lambda x: (-x[0], x[1]))
    result = []
    for _, feature, actual, baseline, z in ranked[:top_n]:
        if feature in ("discount_pct", "shipping_to_revenue_ratio", "trailing_7d_return_rate", "net_margin_pct"):
            text = f"{DRIVER_NAMES[feature]} {actual * 100:.1f}% vs usual {baseline * 100:.1f}%"
        else:
            text = f"{DRIVER_NAMES[feature]} {actual:.1f} vs usual {baseline:.1f}"
        result.append({"feature": feature, "actual": actual, "baseline_median": baseline,
                       "robust_z": z, "text": text})
    return result


def primary_region_for_day(lines: pd.DataFrame, sku: str, event_date: str) -> str:
    day = lines[(lines["sku"] == sku) & (lines["order_date"] == event_date)]
    if day.empty:
        return "ALL"
    by_region = day.groupby("region", observed=True).agg(net_profit=("net_profit", "sum"), orders=("order_id", "nunique"))
    negative = by_region[by_region["net_profit"] < 0]
    if not negative.empty:
        return str(negative.sort_values(["net_profit", "orders"], ascending=[True, False]).index[0])
    return str(by_region.sort_values(["orders", "net_profit"], ascending=[False, True]).index[0])


def _event_truth(frame: pd.DataFrame, events: list[dict]) -> np.ndarray:
    pairs = {(str(r.sku), pd.Timestamp(r.order_date).date()) for r in frame.itertuples()}
    matched = set()
    for idx, row in enumerate(frame.itertuples()):
        sku = str(row.sku); day = pd.Timestamp(row.order_date).date()
        for event in events:
            if sku == event["sku"] and date.fromisoformat(event["start_date"]) <= day <= date.fromisoformat(event["end_date"]):
                matched.add(idx); break
    return np.fromiter((i in matched for i in range(len(frame))), dtype=bool, count=len(frame))


def _event_recall(frame: pd.DataFrame, events: list[dict]) -> tuple[int, int, float]:
    found = 0
    for event in events:
        start, end = pd.Timestamp(event["start_date"]), pd.Timestamp(event["end_date"])
        hit = frame[(frame["sku"] == event["sku"]) & frame["order_date"].between(start, end)]
        found += int(not hit.empty)
    total = len(events)
    return found, total, found / total if total else 0.0


def _at_k(ranked: pd.DataFrame, k: int, events: list[dict]) -> dict:
    take = ranked.head(min(k, len(ranked)))
    truth = _event_truth(take, events)
    hits, total, recall = _event_recall(take, events)
    return {"requested_k": int(k), "rows_scored": int(len(take)), "precision": float(truth.mean()) if len(truth) else 0.0,
            "events_found": hits, "events_total": total, "event_recall": float(recall)}


def score_sku_days(sku_days: pd.DataFrame, lines: pd.DataFrame,
                   events_path: str | Path | None = None, db_path: str | Path | None = None,
                   contamination: float = CONTAMINATION) -> tuple[pd.DataFrame, dict]:
    if not 0 < contamination <= 0.5:
        raise ValueError("contamination must be in (0, 0.5]")
    events_file = Path(events_path) if events_path else ROOT / "data" / "raw" / "planted_events.json"
    db_file = Path(db_path) if db_path else ROOT / "data" / "warehouse.db"
    events = json.loads(events_file.read_text(encoding="utf-8"))
    candidate = sku_days[sku_days["order_count"] >= MIN_ORDERS_PER_SKU_DAY].copy()
    cold_start = candidate[candidate["prior_active_days_28"] < 7]
    eligible = candidate[candidate["prior_active_days_28"] >= 7].dropna(subset=robust_z_columns()).copy()
    if len(eligible) < 20:
        raise ValueError(f"only {len(eligible)} SKU-days have at least 7 prior active days; need at least 20")
    zcols = robust_z_columns()
    z = eligible[zcols].replace([np.inf, -np.inf], np.nan).fillna(0.0).to_numpy(dtype="float64")
    if not np.isfinite(z).all():
        raise ValueError("anomaly detector matrix contains non-finite robust z-scores")
    model = IsolationForest(n_estimators=300, contamination=float(contamination), random_state=SEED, n_jobs=-1)
    model.fit(z)
    eligible["anomaly_score"] = -model.decision_function(z)
    eligible["is_anomaly"] = model.predict(z) == -1
    ranked = eligible.sort_values(["anomaly_score", "sku", "order_date"], ascending=[False, True, True]).reset_index(drop=True)
    flagged = ranked[ranked["is_anomaly"]].copy()
    baseline_ranked = eligible.sort_values(["net_margin_pct", "sku", "order_date"], ascending=[True, True, True]).reset_index(drop=True)
    total_flagged = int(len(flagged))
    detector_at = {str(k): _at_k(ranked, k, events) for k in (20, 50)}
    detector_at["flagged_count"] = _at_k(flagged, total_flagged, events)
    baseline_at = {str(k): _at_k(baseline_ranked, k, events) for k in (20, 50)}
    baseline_at["flagged_count"] = _at_k(baseline_ranked, total_flagged, events)

    inserts = []
    for _, row in flagged.iterrows():
        event_date = pd.Timestamp(row["order_date"]).date().isoformat()
        drivers = build_drivers(row)
        inserts.append((str(row["sku"]), event_date, primary_region_for_day(lines, str(row["sku"]), event_date),
                        float(row["anomaly_score"]), json.dumps(drivers, allow_nan=False, separators=(",", ":")), MODEL_VERSION))
    with sqlite3.connect(str(db_file)) as conn:
        conn.execute("BEGIN")
        conn.execute("DELETE FROM ml_anomalies")
        conn.executemany("INSERT INTO ml_anomalies(sku,event_date,primary_region,score,drivers_json,model_version) VALUES(?,?,?,?,?,?)", inserts)
        conn.commit()

    metrics = {
        "model": "IsolationForest", "model_version": MODEL_VERSION, "seed": SEED,
        "min_orders_per_sku_day": MIN_ORDERS_PER_SKU_DAY, "contamination": float(contamination),
        "raw_features": RAW_ANOMALY_FEATURES, "baseline": "lowest net_margin_pct on the exact eligible SKU-day set",
        "eligible_sku_days": int(len(eligible)), "candidate_sku_days": int(len(candidate)),
        "excluded_cold_start_rows": int(len(cold_start)), "cold_start_rule": "fewer than 7 active SKU-days in prior 28 calendar days",
        "flagged_rows": total_flagged, "detector": detector_at, "lowest_margin_baseline": baseline_at,
        "evaluation_note": "Top-K event precision/recall is descriptive event-window overlap; planted events were not used to fit or tune the detector.",
    }
    return flagged.reset_index(drop=True), metrics
