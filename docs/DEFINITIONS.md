# Financial definitions

- Money is stored as **integer cents** in both engines and converted to dollars (2 decimal places) at the API boundary and in memo `facts`. No floats in financial DB columns.
- Rounding rule: whenever integer-cent division is required (refunds, shipping allocation tie-breaks, simulator discount caps), use Python `decimal.Decimal` with `ROUND_HALF_UP` (half away from zero).
- Fact grain: `fact_sales` has one row per valid order line `(order_id, line_number)`.
- `gross_sales = unit_price * quantity` (integer cents).
- `discount_amount` is an absolute integer-cent amount for the line (`0 <= discount_amount <= gross_sales`). `discount_pct = discount_amount / gross_sales`.
- `cogs = unit_cost * (quantity - restocked_qty)`. COGS is incurred only for units not returned to stock.
- `shipping_cost` is an order-level fee (after 99th-percentile regional winsorization) allocated across **valid loaded lines of that order** in proportion to `gross_sales`, using largest-remainder integer-cent rounding (ties broken deterministically by `line_number`) so allocated cents sum strictly to the order's winsorized fee.
- `refund_amount` covers returned units on the line: `round_half_up((returned_qty / quantity) * (gross_sales - discount_amount))` in integer cents. If multiple partial returns hit the same line, clamp cumulative `returned_qty <= quantity` and `restocked_qty <= returned_qty`, and distribute the rounded total across `fact_returns` rows using largest-remainder rounding so `SUM(fact_returns.refund_amount)` strictly equals `fact_sales.refund_amount` on every line. Refund is stored once on the line and never double-counted.
- `is_first_order`: `1` if the order is that customer's earliest valid order chronologically (ordered by `order_date`, tie-break `order_id`), else `0`. Stored on `fact_sales` so views expose it without customer PII.
- `net_profit = gross_sales - discount_amount - cogs - shipping_cost - refund_amount`, computed once in the ETL and read by every view.
- `Net Margin % = net_profit / (gross_sales - discount_amount)`. Percentages are always recomputed from summed numerators and denominators, never averaged.
- Dashboard filters apply to `order_date`, `region`, and `category` in `vw_sales_enriched`; ISO date boundaries are inclusive. KPI month-over-month deltas compare the latest month in the filtered result with the immediately preceding calendar month, and are null when that prior month has no rows.
- API currency values are dollars rounded to two decimals after integer-cent aggregation. API percentage values are percentage points (for example, `12.5` means 12.5%), except simulator `recovery_pct_of_discount_spend`, which is a ratio in `[0,1]` and must be multiplied by 100 for display.
- `ml_anomalies` rows are SKU/day/primary-region grain. Date and region filters apply; category does not, so the API exposes a note when a category filter is selected.
- A successful data endpoint includes `db_engine`. AI results additionally include `mode` (`offline_template` or `llm`). Errors return a stable error code, user-safe message, and opaque correlation ID; validation errors may include field-level messages.
