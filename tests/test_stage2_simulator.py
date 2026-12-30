import pandas as pd
import pytest

from ai.simulator import SHIPPING_RECOVERY_RATE, simulate_margin_recovery


def test_discount_cap_and_integer_cent_example():
    lines = pd.DataFrame([{"order_id": "o1", "gross_sales": 10003, "discount_amount": 2510,
                           "shipping_cost": 101, "net_profit": 500}])
    result = simulate_margin_recovery(lines, {"o1": 10003}, cap_pct=25.0, shipping_threshold=200.0)
    # 25% of 10,003c rounds half-up to 2,501c; 9c discount + 51c shipping = 60c recovery.
    assert result["delta_cents"] == 60
    assert result["projected_net_profit_cents"] == 560
    assert result["shipping_recovery_rate"] == SHIPPING_RECOVERY_RATE == 0.5
    assert result["demand_unchanged_upper_bound"] is True


def test_full_order_lookup_controls_shipping_on_filtered_category():
    filtered = pd.DataFrame([
        {"order_id": "multi", "gross_sales": 6000, "discount_amount": 0, "shipping_cost": 201, "net_profit": 800},
        {"order_id": "small", "gross_sales": 7000, "discount_amount": 0, "shipping_cost": 201, "net_profit": 800},
    ])
    result = simulate_margin_recovery(filtered, {"multi": 15000, "small": 9000}, cap_pct=35.0, shipping_threshold=100.0)
    assert result["delta_cents"] == 101
    assert result["orders_affected"] == 1
    assert result["lines_affected"] == 1


def test_lower_cap_affects_at_least_as_many_lines_and_no_demand_delta_is_nonnegative():
    lines = pd.DataFrame([
        {"order_id": "a", "gross_sales": 10000, "discount_amount": 3000, "shipping_cost": 0, "net_profit": 1000},
        {"order_id": "b", "gross_sales": 10000, "discount_amount": 1500, "shipping_cost": 0, "net_profit": 500},
        {"order_id": "c", "gross_sales": 10000, "discount_amount": 500, "shipping_cost": 0, "net_profit": 200},
    ])
    lookup = {"a": 10000, "b": 10000, "c": 10000}
    low = simulate_margin_recovery(lines, lookup, cap_pct=10.0)
    high = simulate_margin_recovery(lines, lookup, cap_pct=25.0)
    at_max = simulate_margin_recovery(lines, lookup, cap_pct=35.0)
    assert low["lines_affected"] >= high["lines_affected"]
    assert low["delta_cents"] >= 0 and high["delta_cents"] >= 0
    assert at_max["delta_cents"] == 0


@pytest.mark.parametrize("kwargs", [
    {"cap_pct": 4.99}, {"cap_pct": 35.01}, {"cap_pct": float("nan")},
    {"cap_pct": 10.0, "lost_order_share": -0.1}, {"cap_pct": 10.0, "lost_order_share": 1.1},
    {"cap_pct": 10.0, "shipping_threshold": -1.0},
])
def test_out_of_range_inputs_raise(kwargs):
    lines = pd.DataFrame([{"order_id": "x", "gross_sales": 100, "discount_amount": 10, "shipping_cost": 10, "net_profit": 20}])
    with pytest.raises(ValueError):
        simulate_margin_recovery(lines, {"x": 100}, **kwargs)
