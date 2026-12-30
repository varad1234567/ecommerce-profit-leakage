"""Pure what-if simulator using integer cents and ROUND_HALF_UP for every allocation."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from collections.abc import Mapping
import math
import pandas as pd

SHIPPING_RECOVERY_RATE = 0.5


def _round_half_up(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _money_dollars(cents: int) -> float:
    return float(Decimal(cents).scaleb(-2).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _integer_cents(value, field: str, row_index) -> int:
    if isinstance(value, bool) or not isinstance(value, (int,)) and not hasattr(value, "__index__"):
        raise ValueError(f"{field} on row {row_index} must be integer cents")
    return int(value)


def simulate_margin_recovery(
    filtered_lines: pd.DataFrame,
    full_order_gross_sales_cents: Mapping[str, int],
    cap_pct: float,
    shipping_threshold: float | None = None,
    lost_order_share: float = 0.0,
) -> dict:
    """Simulate a discount cap and optional below-threshold shipping chargeback.

    The lookup is always keyed by the full unfiltered order's gross sales in cents. A
    filtered category slice therefore cannot trigger the shipping threshold on its own.
    `delta` is the fraction of original discount spend recovered plus eligible shipping
    recovery after demand response, less expected profit lost on lost orders.
    """
    if isinstance(cap_pct, bool) or not isinstance(cap_pct, (int, float)) or not math.isfinite(float(cap_pct)) or not 5.0 <= float(cap_pct) <= 35.0:
        raise ValueError("cap_pct must be between 5.0 and 35.0")
    if isinstance(lost_order_share, bool) or not isinstance(lost_order_share, (int, float)) or not math.isfinite(float(lost_order_share)) or not 0.0 <= float(lost_order_share) <= 1.0:
        raise ValueError("lost_order_share must be between 0.0 and 1.0")
    threshold_cents = None
    if shipping_threshold is not None:
        if isinstance(shipping_threshold, bool) or not isinstance(shipping_threshold, (int, float)) or not math.isfinite(float(shipping_threshold)) or float(shipping_threshold) < 0:
            raise ValueError("shipping_threshold must be a finite dollar amount >= 0")
        threshold_cents = _round_half_up(Decimal(str(shipping_threshold)) * 100)
    required = {"order_id", "gross_sales", "discount_amount", "shipping_cost", "net_profit"}
    missing = sorted(required - set(filtered_lines.columns))
    if missing:
        raise ValueError(f"filtered_lines is missing columns: {missing}")

    cap_rate = Decimal(str(cap_pct)) / Decimal(100)
    lost_share = Decimal(str(lost_order_share))
    retained_share = Decimal(1) - lost_share
    baseline = 0
    total_discount = 0
    baseline_revenue = 0
    after_revenue = 0
    delta = 0
    affected_orders: set[str] = set()
    affected_lines = 0
    for index, row in filtered_lines.iterrows():
        oid = str(row["order_id"])
        if oid not in full_order_gross_sales_cents:
            raise ValueError(f"full-order gross-sales lookup is missing order {oid}")
        full_gross = _integer_cents(full_order_gross_sales_cents[oid], "full_order_gross_sales_cents", index)
        gross = _integer_cents(row["gross_sales"], "gross_sales", index)
        discount = _integer_cents(row["discount_amount"], "discount_amount", index)
        shipping = _integer_cents(row["shipping_cost"], "shipping_cost", index)
        profit = _integer_cents(row["net_profit"], "net_profit", index)
        if gross < 0 or not 0 <= discount <= gross or shipping < 0:
            raise ValueError(f"invalid financial inputs on row {index}")
        cap_amount = _round_half_up(cap_rate * gross)
        new_discount = min(discount, cap_amount)
        saved = discount - new_discount
        eligible_shipping = threshold_cents is not None and full_gross < threshold_cents
        shipping_recovery = _round_half_up(Decimal(shipping) * Decimal(str(SHIPPING_RECOVERY_RATE))) if eligible_shipping else 0
        affected = saved > 0 or shipping_recovery > 0
        baseline += profit
        total_discount += discount
        original_revenue = gross - discount
        baseline_revenue += original_revenue
        if affected:
            expected_delta = _round_half_up(retained_share * Decimal(saved + shipping_recovery) - lost_share * Decimal(profit))
            after_revenue += _round_half_up(retained_share * Decimal(gross - new_discount))
            affected_lines += 1
            affected_orders.add(oid)
        else:
            expected_delta = 0
            after_revenue += original_revenue
        delta += expected_delta

    projected = baseline + delta
    margin_before = float(Decimal(baseline) / baseline_revenue) if baseline_revenue else None
    margin_after = float(Decimal(projected) / after_revenue) if after_revenue else None
    margin_delta_pp = (margin_after - margin_before) * 100 if margin_before is not None and margin_after is not None else None
    recovery_ratio = float(Decimal(delta) / total_discount) if total_discount else None
    assumptions = [
        "Returns and cost of goods remain as recorded; the simulator changes only capped discounts and eligible shipping recovery.",
        "Shipping recovery equals 50% of each eligible line's allocated shipping_cost; eligibility uses full-order gross sales from the supplied lookup.",
        "With lost_order_share=0, demand is unchanged and results are an upper bound. With s>0, each affected line's delta is ROUND_HALF_UP((1-s)*(discount_saved+shipping_recovery)-s*original_net_profit).",
        "Margin uses merchandise net sales (gross_sales minus discounts) as its denominator; customer shipping recovery remains in net profit and is not added to merchandise sales.",
        "recovery_pct_of_discount_spend is the ratio delta / total_original_discounts, returned as a fraction (0.25 means 25%).",
    ]
    return {
        "baseline_net_profit": _money_dollars(baseline), "projected_net_profit": _money_dollars(projected), "delta": _money_dollars(delta),
        "baseline_net_profit_cents": baseline, "projected_net_profit_cents": projected, "delta_cents": delta,
        "orders_affected": len(affected_orders), "lines_affected": affected_lines,
        "margin_before_pct": margin_before * 100 if margin_before is not None else None,
        "margin_after_pct": margin_after * 100 if margin_after is not None else None,
        "margin_delta_pp": margin_delta_pp,
        "recovery_pct_of_discount_spend": recovery_ratio,
        "recovery_denominator": "total_original_discounts",
        "shipping_recovery_rate": SHIPPING_RECOVERY_RATE,
        "demand_unchanged_upper_bound": float(lost_order_share) == 0.0,
        "assumptions": assumptions,
    }
