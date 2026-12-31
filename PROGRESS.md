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

## Stage 3 — guarded AI and grounding

- [x] Confirm Stages 1 and 2 are committed and existing tests pass
- [x] Add dotenv-backed Gemini client with offline fallback
- [x] Add token-aware SQL guard and adversarial tests
- [x] Add introspected NL-to-SQL engine with read-only execution and deterministic offline presets
- [x] Add filtered memo facts, simulator integration, grounded offline/LLM memo, and safe exports
- [x] Add numerical grounding verifier and security tests
- [x] Run Stage 3 gate, update results, and commit Stage 3

### Stage 3 plan

1. Pin `sqlparse`, implement the SQL validator and test its token, relation, function, and row-limit rules.
2. Implement Gemini/offline clients and a schema-introspected, validated NL-to-SQL engine with read-only SQLite execution.
3. Build dashboard-aligned memo facts, offline template, number verifier, escaped HTML, and export helpers.
4. Add the required unit, adversarial, and mocked-LLM tests; run the complete test gate; record verified limits and commit.

### Stage 3 results

- Confirmed Stage 1 commit `a5013dd` and Stage 2 commit `dd7832e`; before Stage 3, the existing suite passed 21 tests.
- Added dotenv-backed official Gemini SDK integration with a 20-second HTTP timeout, one transient retry, and a secret-safe offline fallback. No Gemini key was configured, so the live Gemini test was skipped; offline templates were exercised.
- Added `sqlparse` token scanning with 40 adversarial cases, 13 valid-query cases, relation/CTE and function allowlists, Unicode/comment checks, semicolon handling, and top-level 100-row limit clamping.
- All 8 canonical offline NL-to-SQL presets executed successfully against SQLite and passed `validate_sql()`. The live-schema prompt is built by introspecting all 5 allowlisted views. SQLite uses a read-only URI, `query_only`, and a five-second progress deadline.
- Added parameterized filtered memo facts, date/region-aware anomaly facts, a fixed 15% discount-cap simulation, dollars-only currency facts, offline and mocked-LLM memos, safe HTML and CSV/Markdown exports, and unit-aware number verification.
- Final full gate: `py -m pytest -q` — **97 passed, 1 skipped, 1 third-party Google SDK deprecation warning**. Targeted Stage 3 gate after restoring Stage 2 anomaly rows: **76 passed, 1 skipped**, same warning. `py -m compileall -q ai backend tests` and `git diff --check` passed.
- Real offline memo smoke check returned `status=ok`, `mode=offline_template`, `db_engine=sqlite`, `grounding_score=1.0`, 19,940 orders, 5 anomaly rows, and a 15.0% cap scenario.
- The full test gate reruns the Stage 1 ETL integration test, which replaces the local ignored database and clears `ml_anomalies`. Restored its 5 Stage 2 anomaly rows with the existing Stage 2 detector; no Stage 2 source or model was changed.
- **Not verified:** live Gemini execution (no key configured); MySQL execution/read-only account (127.0.0.1:3306 is unreachable). The numerical verifier establishes that a number exists in facts but cannot confirm semantic attribution to the correct metric.

## Stage 3.1 — security and unit hotfix

- [x] Recurse through all SQL token groups and recognize outer join variants
- [x] Fix ratio summary scale, fenced LLM SQL, and unsafe-intent matching
- [x] Correct anomaly-count grounding unit and document its filter grain
- [x] Run full tests and commit before Stage 4

### Stage 3.1 results

- Added regressions for nested `WHERE`/`EXISTS`/scalar/`CASE` subqueries and LEFT, INNER, CROSS, and NATURAL joins; every forbidden relation was blocked.
- Summary percentages now match `_api_money_rows()` after the same percent scaling and two-decimal conversion. A single surrounding SQL code fence is removed before SQL validation. “Drop Shipping” is accepted as category text while write-intent phrases remain refused before an LLM call.
- Anomaly count facts use `unit=count` and labels such as `5 anomalies`. The memo facts explain that anomalies are date/primary-region filtered, not category filtered.
- `py -m pytest -q`: **111 passed, 1 skipped, 1 third-party SDK deprecation warning**. Commit: `stage 3.1: fix sql guard bypasses and unit bugs`.

## Stage 4 — API, dashboard, docs

- [x] Implement validated FastAPI endpoints and uniform error envelopes
- [x] Build local Chart.js executive dashboard and accessible interactions
- [x] Add Stage 4 API and browser smoke tests
- [x] Measure warm dashboard endpoint latency
- [x] Finalize docs and run gates
- [x] Commit Stage 4

### Stage 4 plan

1. Build Pydantic request/response contracts, shared filter checks, rate limiting, and parameterized API queries over the read-only database helpers.
2. Add dashboard tabs, local charting, AI and simulator interactions, exports, loading/error/empty states, and accessible modal behavior.
3. Add API validation/error-envelope tests, browser smoke tests where Playwright/Chromium are available, and a 30-request-per-endpoint latency benchmark.
4. Finalize definitions, decisions, Power BI notes, and README diagrams/limitations; run all gates and commit Stage 4.

### Stage 4 results

- Added FastAPI health, filter, KPI, waterfall, discount-band, region, SKU, anomaly, model-metrics, simulation, AI, export, and data-quality routes. JSON data responses carry `db_engine`; AI responses also carry `mode`. Downloads expose `X-DB-Engine`. Request validation, HTTP failures, and unexpected errors use the standard error envelope; unexpected responses do not include exception text.
- API checks cover normal data and memo responses plus invalid dates/filters, SKU sort/order and pagination, simulation bounds, blank question, bad export format, missing metrics, rate limiting, file attachments, and secret-safe health output. `tests/test_stage4_api.py`: 12 passed.
- Added a local Chart.js 4.6.4 dashboard with five keyboard-operable tabs, global filters, responsive charts/tables, AI preset and memo workflows, simulator controls, data-quality view, safe text rendering, and a focus-managed modal. Playwright 1.66.1 and Chromium 161.0.8219.4 were installed under the ignored `.test-deps` directory. Browser smoke: 2 passed, zero console/page errors. It exercised KPIs, filter requests, projected-profit slider updates, preset query results, unsafe-query refusal, memo grounding badge, export, and intercepted KPI rendering.
- Browser checks found and fixed one issue: empty date controls were sent as empty strings in simulator/memo JSON filters. Blank controls are now omitted.
- Warm in-process TestClient benchmark, 30 measured requests per endpoint (milliseconds, p50 / p95): health 0.92 / 1.38; filters 142.04 / 155.40; KPIs 86.00 / 96.86; waterfall 77.95 / 88.92; discount bands 72.94 / 85.66; regions 68.43 / 82.02; SKUs 195.23 / 215.05; anomalies 2.87 / 3.25; ML metrics 1.71 / 2.13; data quality 2.66 / 3.58. All returned HTTP 200 and all p95 values were below 500 ms on this local SQLite run.
- Full gate: `py -m pytest -q` — **125 passed, 1 skipped, 2 dependency deprecation warnings** in 55.20 seconds. `py` launcher itself reports “No installed Python found”; commands used `C:\Users\Asus\AppData\Local\Programs\Python\Python314\python.exe` with `.test-deps` on `PYTHONPATH`.
- The full test gate rebuilt the ignored SQLite warehouse. Current reconciliation reports zero row-accounting deltas and zero independent net-profit delta: pandas and database both total 251,774,611 cents ($2,517,746.11). Stage 1 latest logged accounting includes 20,300 raw / 19,940 loaded orders and 60,900 raw / 59,342 loaded order items.
- Verified ignored artifacts: `models/risk_model.joblib`, `.env`, and `data/warehouse.db`. Added `README.md`, Mermaid ER and AI diagrams, setup/security/Power BI instructions, measured Stage 2 results and limitations, and finalized `docs/DEFINITIONS.md`, `docs/DECISIONS.md`, and `docs/powerbi.md`.
- **Not verified:** live Gemini requests (no configured key); MySQL connectivity/read-only grants (local MySQL was unavailable). Browser smoke is verified only on local Chromium/SQLite, and the in-memory rate limiter is per process.
