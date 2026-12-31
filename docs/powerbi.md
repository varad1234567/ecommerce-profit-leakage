# Power BI exports and connections

Stage 1 writes one CSV per analytical view under `exports/powerbi/`. In Power BI Desktop, use **Get data → Text/CSV**, select each export, confirm UTF-8 and comma delimiters, and load the tables. Money columns are integer cents; divide by 100 for display as currency. Recompute percentages from summed numerator/denominator fields when making filtered visuals.

Recommended report pages:

1. **Executive margin** — monthly gross sales, discounts, refunds, COGS, allocated shipping, and net profit; line chart by `year_month`.
2. **Discount and SKU** — discount band totals and `vw_margin_killing_skus`; use category slicers and show sample size alongside return rate and margin.
3. **Regions** — revenue, allocated shipping, net profit, margin, and shipping-to-revenue ratio by region.
4. **Risk diagnostics** — anomaly rows and model metrics with a clear label that these are synthetic-data diagnostics, not validated alerts.

Create explicit measures for dollars and ratios. For example, net margin should divide `SUM(net_profit_cents)` by `SUM(gross_sales_cents) - SUM(discount_cents)` and multiply by 100 only when a percent-point display is wanted. Do not average per-line margin percentages. Use the same date dimension for all date slicers and document that returns are attributed to order date.

For direct MySQL use, choose **Get data → MySQL database**, enter the host and database from `.env`, provide credentials through the protected connector credential prompt, and import the five views. Create a dedicated read-only account with SELECT grants only on the views listed in [DECISIONS.md](DECISIONS.md); do not reuse an administrator login. The local run defaults to SQLite; direct MySQL connectivity was not available in the recorded Stage 3 environment.
