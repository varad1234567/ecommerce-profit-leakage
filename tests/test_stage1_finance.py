from etl.cleaning import first_line_rejection
from etl.finance import cogs_cents, largest_remainder, net_profit_cents, refund_cents
from etl.pipeline import parse_date


def test_cleaning_precedence_and_mixed_date_formats():
    assert parse_date("2025-03-05") == "2025-03-05"
    assert parse_date("05/03/2025") == "2025-03-05"
    assert parse_date("Mar 5, 2025") == "2025-03-05"
    assert first_line_rejection(-2, 0, 0, False, False) == "non_positive_quantity"
    assert first_line_rejection(1, 0, 1, False, False) == "non_positive_unit_price"
    assert first_line_rejection(1, 100, 1, False, False) == "orphan_order"
    assert first_line_rejection(1, 100, 1, True, False) == "orphan_product"
    assert first_line_rejection(1, 100, 1, True, True) is None


def test_three_order_hand_worked_exact_cents():
    # Order 1: two full price units, no returns.
    q1 = {1: 100}
    assert sum(q1.values()) == 100
    c1 = cogs_cents(600, 2, 0)
    p1 = net_profit_cents(2000, 0, c1, 100, 0)
    assert (c1, p1) == (1200, 700)

    # Order 2: one returned and fully restocked unit; COGS is zero for that unit.
    c2 = cogs_cents(600, 1, 1)
    r2 = refund_cents(1, 1, 1000, 0)
    p2 = net_profit_cents(1000, 0, c2, 100, r2)
    assert (c2, r2, p2) == (0, 1000, -100)

    # Order 3: two partial returns across two return rows, neither restocked.
    c3 = cogs_cents(700, 3, 0)
    r3 = refund_cents(2, 3, 3000, 300)
    child_refunds = largest_remainder(r3, [(1, 1), (2, 1)])
    ship3 = largest_remainder(301, [(1, 3000)])[1]
    p3 = net_profit_cents(3000, 300, c3, ship3, r3)
    assert (c3, r3, sorted(child_refunds.values()), ship3, p3) == (2100, 1800, [900, 900], 301, -1501)
    assert sum(child_refunds.values()) == r3


def test_shipping_largest_remainder_is_deterministic_and_exact():
    allocation = largest_remainder(101, [(3, 1), (1, 1), (2, 1)])
    assert allocation == {1: 34, 2: 34, 3: 33}
    assert sum(allocation.values()) == 101
