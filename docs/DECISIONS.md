# Stage 1 decisions

- Use 20,000 generated orders and 3 lines per order (60,000 base lines), exceeding the requested 50,000-line floor while keeping local rebuilds practical.
- Represent money as integer cents in every fact/dimension monetary field. Raw input uses decimal dollar strings to resemble source-system CSV exports; ETL converts once at ingestion.
- Generate events against deterministic SKU/region/date slices. Shipping surges are capped at 4x the local baseline and remain below each regional 99th-percentile threshold by using a larger ordinary shipping population.
- Preserve raw CSVs and manifests as generator outputs. The loader fully replaces only the project database in one transaction; dimensional surrogate keys derive from sorted natural keys.
- Keep the ETL implementation in standard-library Python plus pandas for independent reconciliation, and use SQLite by default because local MySQL is not reachable.
- Database schemas are authored separately for SQLite and MySQL; analytics views avoid engine-specific date functions and use only precomputed `dim_date` fields.
- Stage 2 adds non-PII `order_id` to `vw_sales_enriched` so SKU-day features can count distinct orders and the simulator can apply shipping eligibility using the supplied full-order gross-sales lookup. Customer identifiers and all customer PII remain absent from the view.
- Stage 2 return features are attributed to the order date (the date present in `vw_sales_enriched`), not return-arrival date, because the model is evaluating order-day margin behavior.
- Classifier temporal boundaries are 2024-01-01 through 2025-06-30 for train, 2025-07-01 through 2025-09-30 for validation, and 2025-10-01 through 2025-12-31 for test. Validation PR-AUC selects the model; validation F1 selects its decision threshold; ties in PR-AUC break on validation F1, then LogisticRegression.
- The anomaly detector uses contamination 0.01 without tuning against planted events. Lowest-net-margin SKU-days form the same-K unsupervised baseline. Driver text reports the largest absolute robust z-scores and is descriptive, not SHAP.
- The simulator takes full-order gross sales in integer cents. Shipping recovery adds 50% of eligible allocated shipping cost to projected profit; expected demand loss scales both price recovery and shipping recovery by `(1-lost_order_share)` while subtracting `lost_order_share * original_net_profit` on affected lines.
- Stage 3 routes Gemini through the official `google-genai` SDK, loads credentials/model settings from `.env`, and uses offline templates whenever no key is configured or a provider request fails. A single canonical `PRESET_QUESTIONS` list drives offline query matching and future UI chips.
- Stage 3 NL-to-SQL returns only one allowlisted `SELECT`/non-recursive `WITH` query after token-based validation. The guard clamps top-level results to 100 rows. SQLite uses a file URI in read-only mode plus `query_only` and a five-second progress deadline.
- MySQL NL-to-SQL uses `MYSQL_READONLY_USER` / `MYSQL_READONLY_PASSWORD` when configured and starts a read-only transaction with `MAX_EXECUTION_TIME=5000`. Without those values, it uses the configured `MYSQL_USER` account, sets the session read-only, reports/logs `shared_account`, and recommends a dedicated account with these exact grants (replace the sample password and host for the deployment):
  `CREATE USER 'app_readonly'@'127.0.0.1' IDENTIFIED BY '<deployment-secret>';`
  `GRANT SELECT ON ecommerce_profit_leakage.vw_monthly_margin_waterfall TO 'app_readonly'@'127.0.0.1';`
  `GRANT SELECT ON ecommerce_profit_leakage.vw_margin_killing_skus TO 'app_readonly'@'127.0.0.1';`
  `GRANT SELECT ON ecommerce_profit_leakage.vw_discount_band_impact TO 'app_readonly'@'127.0.0.1';`
  `GRANT SELECT ON ecommerce_profit_leakage.vw_regional_profitability TO 'app_readonly'@'127.0.0.1';`
  `GRANT SELECT ON ecommerce_profit_leakage.vw_sales_enriched TO 'app_readonly'@'127.0.0.1';`
  `GRANT SELECT ON ecommerce_profit_leakage.ml_anomalies TO 'app_readonly'@'127.0.0.1';`
- Memo fact filters are limited to start/end date, region, category, and customer segment. Currency fact `raw_value` is dollars (not stored cents); source DB calculations stay in integer cents. The fixed memo simulator uses a 15% cap and unchanged-demand upper-bound assumption.
- Numerical grounding checks whether figures exist in the fact set with unit-aware tolerance; it does not verify that a figure is attributed to the correct metric. `memo_html` escapes all generated Markdown text before placing it in HTML.
- Stage 4 keeps the API and static dashboard in one FastAPI origin, so browser requests need no CORS policy. JSON analytics use a common envelope with `db_engine`; downloadable report responses expose the same engine in `X-DB-Engine` because their body must remain a file format.
- API filtering validates date order and catalog values before issuing parameterized view queries. User-controlled SKU sort names map through a fixed SQL-column allowlist. The in-memory AI limiter is intentionally process-local; multi-worker deployments need a shared limiter.
- The dashboard vendors Chart.js locally and renders returned text through DOM text nodes. Simulator controls send assumptions to the existing integer-cent business logic rather than reimplementing calculations in JavaScript.
- Browser verification uses a locally installed Playwright Chromium. Latency measurements use warmed in-process TestClient requests on the generated SQLite warehouse; they are reproducible for this checkout but do not include external network or production concurrency.
