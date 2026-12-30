"""Canonical leakage-safe classifier and prior-only SKU/day features."""
from __future__ import annotations

import sqlite3
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "warehouse.db"
FEATURE_COLUMNS = [
    "category", "region", "customer_segment", "quantity", "unit_price",
    "discount_pct", "gross_sales", "month", "is_first_order",
]
FORBIDDEN_COLUMNS = {
    "unit_cost", "cogs", "shipping_cost", "refund_amount", "net_profit",
    "returned_qty", "restocked_qty", "is_loss_making_line", "net_margin_pct",
    "shipping_to_revenue_ratio", "trailing_7d_return_rate", "return_rate",
    "total_erosion", "loss_rank", "avg_discount_pct", "is_anomaly", "anomaly_score",
}
RAW_ANOMALY_FEATURES = ["discount_pct", "shipping_to_revenue_ratio", "trailing_7d_return_rate", "net_margin_pct", "units_sold"]
MIN_ORDERS_PER_SKU_DAY = 2
CONTAMINATION = 0.01
ROBUST_EPS = 1e-6


def load_order_lines(db_path: str | Path = DB_PATH) -> pd.DataFrame:
    """Load the Stage 1 enriched view; it contains no customer PII."""
    with sqlite3.connect(str(db_path)) as conn:
        frame = pd.read_sql_query("SELECT * FROM vw_sales_enriched ORDER BY order_date, order_id, sku", conn)
    if "order_id" not in frame:
        raise RuntimeError("vw_sales_enriched must expose the non-PII order_id for Stage 2 grain and shipping lookup")
    return frame


def build_order_line_features(lines: pd.DataFrame) -> pd.DataFrame:
    required = {"order_id", "order_date", "category", "region", "customer_segment", "quantity", "unit_price",
                "gross_sales", "discount_amount", "net_profit", "is_first_order"}
    missing = sorted(required - set(lines.columns))
    if missing:
        raise ValueError(f"order-line source is missing columns: {missing}")
    out = lines.copy()
    out["discount_pct"] = np.divide(out["discount_amount"].to_numpy(dtype="float64"),
                                    out["gross_sales"].to_numpy(dtype="float64"),
                                    out=np.zeros(len(out), dtype="float64"),
                                    where=out["gross_sales"].to_numpy(dtype="float64") != 0)
    out["month"] = pd.to_datetime(out["order_date"], format="%Y-%m-%d", errors="raise").dt.month.astype("int64")
    out["is_loss_making_line"] = (out["net_profit"] < 0).astype("int8")
    if set(FEATURE_COLUMNS) & FORBIDDEN_COLUMNS:
        raise AssertionError("canonical classifier features contain forbidden leakage columns")
    if out[FEATURE_COLUMNS].isna().any().any():
        raise ValueError("canonical classifier features contain nulls")
    return out


def _safe_ratio(numerator: pd.Series, denominator: pd.Series) -> pd.Series:
    return numerator.div(denominator.where(denominator.ne(0))).fillna(0.0).astype("float64")


def add_robust_baselines(daily: pd.DataFrame) -> pd.DataFrame:
    """Add 28-calendar-day shifted medians/MADs; every baseline excludes its row's current day."""
    out = daily.sort_values(["sku", "order_date"]).reset_index(drop=True).copy()
    if out.duplicated(["sku", "order_date"]).any():
        raise ValueError("robust baselines require one row per SKU/calendar day")
    active = out["order_count"].gt(0).astype("int16")
    out["prior_active_days_28"] = active.groupby(out["sku"], sort=False).transform(
        lambda s: s.rolling(window=28, min_periods=1).sum().shift(1)
    ).fillna(0).astype("int16")
    for feature in RAW_ANOMALY_FEATURES:
        grouped = out.groupby("sku", sort=False)[feature]
        median = grouped.transform(lambda s: s.rolling(window=28, min_periods=7).median().shift(1))
        mad = grouped.transform(lambda s: s.rolling(window=28, min_periods=7).apply(
            lambda x: float(np.median(np.abs(x - np.median(x)))), raw=True).shift(1))
        out[f"{feature}_baseline_median"] = median
        out[f"{feature}_baseline_mad"] = mad
        scale = (1.4826 * mad).clip(lower=ROBUST_EPS)
        out[f"{feature}_robust_z"] = (out[feature] - median).div(scale)
    return out


def build_sku_day_features(lines: pd.DataFrame) -> pd.DataFrame:
    required = {"order_id", "order_date", "sku", "region", "quantity", "gross_sales", "discount_amount",
                "shipping_cost", "refund_amount", "net_profit", "returned_qty"}
    missing = sorted(required - set(lines.columns))
    if missing:
        raise ValueError(f"SKU-day source is missing columns: {missing}")
    source = lines.copy()
    source["order_date"] = pd.to_datetime(source["order_date"], format="%Y-%m-%d", errors="raise")
    keys = ["sku", "order_date"]
    daily = source.groupby(keys, observed=True).agg(
        order_count=("order_id", "nunique"), units_sold=("quantity", "sum"), gross_sales=("gross_sales", "sum"),
        discount_amount=("discount_amount", "sum"), shipping_cost=("shipping_cost", "sum"),
        refund_amount=("refund_amount", "sum"), net_profit=("net_profit", "sum"), returned_qty=("returned_qty", "sum"),
    ).reset_index()
    all_dates = pd.date_range(daily["order_date"].min(), daily["order_date"].max(), freq="D")
    all_skus = sorted(source["sku"].astype(str).unique())
    grid = pd.MultiIndex.from_product([all_skus, all_dates], names=keys).to_frame(index=False)
    daily = grid.merge(daily, on=keys, how="left", validate="one_to_one")
    numeric = ["order_count", "units_sold", "gross_sales", "discount_amount", "shipping_cost", "refund_amount", "net_profit", "returned_qty"]
    daily[numeric] = daily[numeric].fillna(0).astype("int64")
    revenue_after_discount = daily["gross_sales"] - daily["discount_amount"]
    daily["discount_pct"] = _safe_ratio(daily["discount_amount"], daily["gross_sales"])
    daily["shipping_to_revenue_ratio"] = _safe_ratio(daily["shipping_cost"], revenue_after_discount)
    daily["net_margin_pct"] = _safe_ratio(daily["net_profit"], revenue_after_discount)
    daily = daily.sort_values(keys).reset_index(drop=True)
    trailing_returns = daily.groupby("sku", sort=False)["returned_qty"].transform(
        lambda s: s.rolling(7, min_periods=1).sum()
    )
    trailing_units = daily.groupby("sku", sort=False)["units_sold"].transform(
        lambda s: s.rolling(7, min_periods=1).sum()
    )
    daily["trailing_7d_return_rate"] = _safe_ratio(trailing_returns, trailing_units)
    return add_robust_baselines(daily)


def build_feature_tables(db_path: str | Path = DB_PATH) -> tuple[pd.DataFrame, pd.DataFrame]:
    lines = load_order_lines(db_path)
    return build_sku_day_features(lines), build_order_line_features(lines)
