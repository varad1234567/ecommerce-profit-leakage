"""Small validation helpers documenting strict first-failure precedence."""
from __future__ import annotations


def first_line_rejection(quantity: int, unit_price_cents: int, line_number: int,
                         order_exists: bool, product_exists: bool) -> str | None:
    if quantity <= 0:
        return "non_positive_quantity"
    if unit_price_cents <= 0:
        return "non_positive_unit_price"
    if line_number <= 0:
        return "invalid_line_number"
    if not order_exists:
        return "orphan_order"
    if not product_exists:
        return "orphan_product"
    return None
