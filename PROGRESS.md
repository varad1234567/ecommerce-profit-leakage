# Stage progress

## Stage 1 — data, ETL, star schema, views

- [x] Inspect workspace and runtime prerequisites
- [x] Generate deterministic synthetic raw data and event manifest
- [x] Implement precedence-ordered ETL and audit artifacts
- [x] Create SQLite/MySQL schemas and cross-dialect analytics views
- [x] Reconcile facts, views, allocations, and planted events
- [x] Add Stage 1 tests and Power BI exports/docs
- [x] Run Stage 1 gate
- [x] Commit Stage 1

Initial environment notes: the project directory was absent; the Windows `py` launcher reports no registered Python installations although Python 3.13.12 and 3.14.3 executables exist. MySQL on localhost:3306 is unreachable. PyPI was initially unreachable and then became available after network permission; global pip writes were denied, so pytest/pandas test dependencies were installed under the ignored project-local `.test-deps/` directory.

### Plan

1. Create the Stage 1 folder skeleton and pinned dependency/docs files. **Done.**
2. Generate seeded raw CSVs with explicit anomaly/event manifests. **Done.**
3. ETL into an FK-enforced SQLite star schema, with integer-cent accounting and deterministic IDs. **Done.**
4. Build the five cross-dialect views, export them, and reconcile independent totals. **Done.**
5. Add fixture and integration tests, run the gates, record remaining environment limits, and commit Stage 1. **Done.**

### Stage 1 results

- Generated raw CSVs: 20,300 order rows (20,000 base + 300 duplicates), 60,900 item rows (60,000 base + 900 duplicates), 4,814 return rows, 5,000 customers, and 500 products.
- Loaded/rejected/dropped: orders 19,940/60/300; lines 59,342/658/900; returns 4,687/80/47; customers 5,000/0/0; products 500/0/0. Every raw-table accounting delta is 0.
- Seeded anomalies: 1,200 null discounts; 300 negative quantities; 300 duplicate orders; 900 duplicate order lines; 47 duplicate returns; 1,000 mixed-format order dates (334 ISO-shaped, 333 slash, 333 month-name); 100 shipping 10x outliers; 1,275 text-variant rows; 60 orphan customers; 180 orphan products; 14 orphan return order keys.
- Detected anomalies are fully recorded in `logs/data_quality_summary.json`; mismatch notes describe inherited anomalies in duplicate rows, primary-reason rejection precedence, parent-order cascades, and ordinary regional top-tail fees flagged by p99 winsorization. ISO-shaped injected dates cannot be distinguished from untouched ISO strings.
- All 20 planted events survived. Seven shipping surges were observed between 1,260 and 1,682 cents, each below its regional p99 limit (2,091–2,289 cents). 40 SKUs have negative aggregate net profit.
- View rows: monthly 24; margin-killing SKUs 500; discount bands 4; regions/states 32; enriched lines 59,342. All six financial totals in each view match `fact_sales` at zero cents. Pandas net-profit recomputation delta is 0 cents. Every line refund and loaded-order shipping allocation reconciles at 0 cents.
- `python -m pytest -q` (using Python 3.14.3 and pinned project-local test dependencies): 6 passed, 1 third-party AnyIO deprecation warning.
- `MySQL not verified`: localhost:3306 was unreachable, so the MySQL DDL and cross-engine view behavior were not executed on a MySQL server. SQLite foreign keys and views were executed successfully.
- The Windows `py` executable itself has no registered Python runtime. Stage commands were run through a temporary PowerShell alias `py` pointing to the installed Python 3.14.3 executable; tests and reconciliation are real Python runs, not mocked.

## Stage 2 — ML and simulator

- [x] Confirm Stage 1 commit and run its tests before Stage 2
- [x] Build leakage-safe order-line and SKU-day feature tables
- [x] Train/evaluate IsolationForest detector against the untrained lowest-margin baseline
- [x] Train/evaluate temporal loss-making-line models and baselines
- [x] Persist selected model and metadata; write finite metrics JSON
- [x] Implement integer-cent what-if simulator
- [x] Add Stage 2 tests, run gates, and commit Stage 2

### Stage 2 plan

1. Add pinned scikit-learn/joblib dependencies and canonical feature definitions.
2. Build as-of-day aggregates and strict prior-28-calendar-day robust baselines; persist only flagged anomaly rows.
3. Train both classifiers on the fixed 18/3/3-month temporal split, tune thresholds on validation only, evaluate baselines and shuffled labels, and save the validation-selected artifact.
4. Implement the pure integer-cent simulator with full-order shipping eligibility.
5. Add Stage 2 tests, run `ai.train`, inspect finite metrics and persisted artifacts, update this checklist, then commit Stage 2.

### Stage 2 results

- Added the exact nine-column classifier feature contract and blocked known direct/derived outcome leakage. SKU/day features use distinct order counts, order-date return attribution, a 28-calendar-day baseline, and a shifted prior-only robust median/MAD. The current SKU/day value is excluded from its baseline.
- Trained 300-tree IsolationForest at contamination 0.01. From 4,359 candidate SKU-days, 3,888 were excluded as cold starts, leaving 471 eligible days and 5 flags. Against the planted event windows, detector and lowest-margin baseline each had 0 precision and 0 event recall at top 20, top 50, and the detector's five-flag count. The planted manifest was not used to tune the detector.
- Classifier split: train through 2025-06-30, validation 2025-07-01 to 2025-09-30, and test 2025-10-01 to 2025-12-31. GradientBoostingClassifier won validation PR-AUC selection (0.5520); test precision 0.5973, recall 0.4926, F1 0.5399, ROC-AUC 0.8175, and PR-AUC 0.5287 at validation-selected threshold 0.8109. Shuffled-label test ROC-AUC was 0.5260.
- Saved `models/risk_model.joblib`, model metadata, and finite `logs/ml_metrics.json`. Repeated `py -m ai.train` produced byte-identical model and metrics files.
- Added the pure integer-cent discount-cap and optional shipping-recovery simulator, with full-order shipping threshold lookup, half-up rounding, lost-order assumptions, and reported margin/recovery fields.
- `py -m pytest -q`: 21 passed, 1 third-party AnyIO deprecation warning. The Stage 1 ETL and reconciliation were rerun after adding the non-PII order ID to `vw_sales_enriched`; all 20 planted events still survived.
- `git diff --check` passed. MySQL remains unverified because localhost:3306 is unreachable.
