"""Shared integer-cent financial primitives used by ETL and fixture tests."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP


def cents(value: str | int | Decimal) -> int:
    return int((Decimal(str(value)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def refund_cents(returned_qty: int, quantity: int, gross_sales: int, discount_amount: int) -> int:
    if quantity <= 0 or returned_qty <= 0:
        return 0
    return int((Decimal(returned_qty) / Decimal(quantity) * Decimal(gross_sales-discount_amount)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def cogs_cents(unit_cost: int, quantity: int, restocked_qty: int) -> int:
    return unit_cost * (quantity - min(quantity, max(0, restocked_qty)))


def net_profit_cents(gross_sales: int, discount_amount: int, cogs: int, shipping_cost: int, refund_amount: int) -> int:
    return gross_sales-discount_amount-cogs-shipping_cost-refund_amount


def largest_remainder(total: int, weighted: list[tuple[int, int]]) -> dict[int, int]:
    if not weighted:
        return {}
    denominator = sum(max(0, weight) for _, weight in weighted)
    if denominator <= 0:
        q, rem = divmod(total, len(weighted))
        return {key: q + (1 if i < rem else 0) for i, key in enumerate(sorted(key for key, _ in weighted))}
    values: dict[int, int] = {}
    remainders = []
    for key, weight in weighted:
        numerator = total * max(0, weight)
        values[key] = numerator // denominator
        remainders.append((numerator % denominator, key))
    for _, key in sorted(remainders, key=lambda x: (-x[0], x[1]))[:total-sum(values.values())]:
        values[key] += 1
    return values
