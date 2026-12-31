# E-Commerce Profit Leakage & Margin Recovery

A staged analytics project built from deterministic synthetic commerce records. It loads audited integer-cent facts into SQLite by default, adds a time-aware line risk model and SKU/day anomaly detector, and exposes a read-only FastAPI dashboard with guarded AI and scenario analysis.

## Clean-clone setup (Windows PowerShell)

Install Python 3.14.3, clone the repository, and open PowerShell in the cloned project directory. If `py` is registered on your machine, create and activate a virtual environment, install the pinned dependencies, generate the synthetic CSVs, load the SQLite warehouse, reconcile it, train the models, run tests, and launch the dashboard in this order:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m etl.generate_data
python -m etl.pipeline
python -m etl.reconcile
python -m ai.train
python -m pytest -q
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`. If PowerShell blocks virtual-environment activation, call `.\.venv\Scripts\python.exe` directly for each `python` command above. If the `py` launcher is not registered, create the environment with `python -m venv .venv` from an installed Python 3.14.3 interpreter. SQLite is the default local engine.

For browser smoke tests, install the matching Chromium browser once with `python -m playwright install chromium`; then run `python -m pytest -q tests/test_stage4_api.py tests/test_smoke_ui.py`. The latency benchmark is `python scripts/bench_latency.py` and makes 30 warm in-process HTTP requests per endpoint. To use Gemini for free-form questions, put `GEMINI_API_KEY` and optional model configuration in an untracked `.env`; without a key, deterministic offline presets and memos remain available. Never commit credentials.

## Architecture

```mermaid
erDiagram
  DIM_DATE ||--o{ FACT_SALES : order_date_key
  DIM_GEOGRAPHY ||--o{ FACT_SALES : geography_key
  DIM_CUSTOMERS ||--o{ FACT_SALES : customer_key
  DIM_PRODUCTS ||--o{ FACT_SALES : product_key
  FACT_SALES ||--o{ FACT_RETURNS : sale_key
  DIM_DATE ||--o{ FACT_RETURNS : return_date_key
  ETL_REJECTS
  ML_ANOMALIES
  DIM_DATE {
    int date_key PK
    string full_date UK
    int year
    int month
    string year_month
    int quarter
    int is_weekend
  }
  DIM_GEOGRAPHY {
    int geography_key PK
    string region
    string state
  }
  DIM_CUSTOMERS {
    int customer_key PK
    string customer_id UK
    string customer_name
    string email
    string phone
    string address
    string customer_segment
  }
  DIM_PRODUCTS {
    int product_key PK
    string product_id UK
    string sku UK
    string product_name
    string category
    int unit_price
    int unit_cost
  }
  FACT_SALES {
    int sale_key PK
    string order_id
    int line_number
    int order_date_key FK
    int geography_key FK
    int customer_key FK
    int product_key FK
    int quantity
    int unit_price
    int gross_sales
    int discount_amount
    int cogs
    int shipping_cost
    int returned_qty
    int restocked_qty
    int refund_amount
    int net_profit
    int is_first_order
  }
  FACT_RETURNS {
    int return_key PK
    string return_id UK
    int sale_key FK
    int return_date_key FK
    int returned_qty
    int restocked_qty
    int refund_amount
  }
  ETL_REJECTS {
    int reject_key PK
    string source_table
    string source_row_id
    string rejection_reason
    string raw_json
  }
  ML_ANOMALIES {
    int anomaly_key PK
    string sku
    string event_date
    string primary_region
    float score
    string drivers_json
    string model_version
  }
```

`FACT_SALES` financial fields are integer cents despite the schema column names. `ML_ANOMALIES` has no foreign-key relationship in `sql/schema_sqlite.sql`.

### AI flows

**Natural-language SQL**

```mermaid
flowchart LR
  Q[Question] --> I[Unsafe-intent check and preset match]
  I -->|supported preset| P[Canonical read-only SQL]
  I -->|other safe question| L[Gemini when configured]
  L --> G[Token SQL guard and allowlist]
  P --> G
  G --> R[Read-only database query, max 100 rows]
  R --> A[Answer summary and result rows]
  F[Date, region, category filters] --> R
```

**CFO memo**

```mermaid
flowchart LR
  F[Date, region, category, segment filters] --> D[Read-only dashboard facts]
  D --> S[Fixed 15% simulator upper-bound scenario]
  D --> T[Offline memo template or Gemini]
  S --> T
  T --> V[Unit-aware grounding check]
  V --> O[Memo and Markdown / HTML export]
```

The two AI features have separate pipelines: NL-to-SQL validates and executes one guarded query; memo generation uses a bounded fact set and checks cited values against those facts.

## Dashboard screenshots

These screenshots show the local SQLite dashboard in its Overview, ML & Simulator, and AI Copilot memo views.

![Overview dashboard](docs/screenshots/overview.png)

![ML and simulator dashboard](docs/screenshots/ml-simulator.png)

![AI Copilot with grounded CFO memo](docs/screenshots/ai-copilot-memo.png)

## Power BI

Use **Get data → Text/CSV** for the Stage 1 files under `exports/powerbi/`. Preserve integer cents and divide by 100 in display measures. Recompute ratios from summed numerators and denominators instead of averaging percentages. For MySQL, connect to the schema and five allowlisted analytics views using a dedicated read-only account. See [docs/powerbi.md](docs/powerbi.md) for details.

## Security and operating boundaries

- API analytics use parameterized filters and read-only database connections. SKU sorting is allowlisted; requests are validated with Pydantic.
- API errors share `{error:{code,message,id}}`; internal exceptions are logged with an opaque ID and are not returned to clients.
- AI SQL is token-validated against allowed views/functions and limited to 100 rows. The API rate limits `/api/ai/*` in memory per client IP; multiple workers do not share counters.
- Gemini credentials come from environment configuration. Health responses expose provider/mode/model metadata but never keys.
- Browser assets, including Chart.js, are served locally. User/API text is inserted with DOM `textContent`.

## Measured findings and limitations

- The synthetic data run contains 59,342 source lines. Stage 2 evaluated 4,359 candidate SKU-days; 3,888 were cold starts and 471 were eligible. The detector flagged 5 rows. Against the planted event windows, it and the lowest-margin baseline each had 0 precision and 0 event recall at top 20, top 50, and the detector's five-row count. These are diagnostic results, not claims of production effectiveness.
- The classifier's held-out test PR-AUC was 0.5287, ROC-AUC 0.8175, precision 0.5973, recall 0.4926, and F1 0.5399 at a validation-selected 0.8109 threshold. The shuffled-label test ROC-AUC was 0.5260. Synthetic labels and data do not establish business performance.
- Category-driven loss risk was more informative than the weak `discount_threshold` baseline in the Stage 2 checks. Do not interpret discount-band association as a causal discount effect.
- Returns are attributed to order date. SKU/day data are sparse and only five anomaly rows were flagged in the recorded run.
- The simulator assumes demand is unchanged unless the user supplies an explicit lost-order share. It is an assumption-driven scenario, not a forecast or causal estimate.
- Free-form live LLM calls require a configured Gemini key. Offline mode supports the canonical presets.
- Grounding verifies that cited values occur in the memo's fact set with unit-aware tolerance; it cannot verify that a figure is assigned to the right business concept.
- MySQL and live Gemini execution were not verified in the recorded Stage 3 run. Latency and browser verification results are recorded in `PROGRESS.md` after local Stage 4 checks.

### Stage 4 verification on the local SQLite warehouse

- Full `python -m pytest -q`: **125 passed, 1 skipped, 2 dependency deprecation warnings** (54.22 seconds). The targeted API and Playwright set passed **14 tests**; the browser suite passed **2 tests** with zero browser console/page errors.
- Playwright **1.66.1** with Chromium **161.0.8219.4** verified rendered KPIs, region-filter requests, simulator slider changes, a preset query, unsafe-query refusal, the memo grounding badge, exports, and intercepted KPI values.
- Warm in-process endpoint latency, **30 measured requests per endpoint**, in milliseconds (p50 / p95): health **0.92 / 1.38**; filters **142.04 / 155.40**; KPIs **86.00 / 96.86**; waterfall **77.95 / 88.92**; discount bands **72.94 / 85.66**; regions **68.43 / 82.02**; SKUs **195.23 / 215.05**; anomalies **2.87 / 3.25**; ML metrics **1.71 / 2.13**; data quality **2.66 / 3.58**. All ten endpoints returned 200; every measured p95 was below 500 ms on this machine.

## Project references

- [Financial definitions](docs/DEFINITIONS.md)
- [Architecture and modeling decisions](docs/DECISIONS.md)
- [Power BI notes](docs/powerbi.md)
- [Stage progress and verification record](PROGRESS.md)
