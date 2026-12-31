# E-Commerce Profit Leakage & Margin Recovery

A staged analytics project built from deterministic synthetic commerce records. It loads audited integer-cent facts into SQLite by default, adds a time-aware line risk model and SKU/day anomaly detector, and exposes a read-only FastAPI dashboard with guarded AI and scenario analysis.

## Run locally

Use Python 3.14.3 (the Windows `py` launcher may need a local alias if it is not configured):

```powershell
py -m pip install -r requirements.txt
py -m pip install playwright
py -m playwright install chromium
py -m pytest -q
py -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`. SQLite is the default local engine. To use Gemini for free-form questions, put `GEMINI_API_KEY` and optional model configuration in an untracked `.env`; without a key, the deterministic offline preset and memo path remains available. Do not place credentials in source control.

The data pipeline and model commands are documented in the Stage 1–3 sections of [PROGRESS.md](PROGRESS.md). Stage 4 checks:

```powershell
py -m pytest -q tests/test_stage4_api.py tests/test_smoke_ui.py
py scripts/bench_latency.py
```

The latency runner warms each endpoint, then reports p50/p95 over 30 measured in-process HTTP calls. Results depend on local hardware and database state.

## Architecture

```mermaid
erDiagram
  DIM_DATE ||--o{ FACT_SALES : dates
  DIM_PRODUCT ||--o{ FACT_SALES : describes
  DIM_REGION ||--o{ FACT_SALES : locates
  DIM_CUSTOMER ||--o{ FACT_SALES : segments
  FACT_SALES ||--o{ FACT_RETURNS : returned_by
  FACT_SALES }o--|| DIM_SHIPPING : allocates
  FACT_SALES {
    int order_id
    int line_number
    int gross_sales_cents
    int discount_cents
    int cogs_cents
    int shipping_cost_cents
    int refund_cents
    int net_profit_cents
  }
```

```mermaid
flowchart LR
  Q[Question] --> P[Preset or Gemini]
  P --> G[Token SQL guard]
  G --> R[Read-only query]
  R --> V[Ground facts and verify figures]
  V --> M[Memo / answer / export]
  F[Date, region, category filters] --> R
  F --> V
  S[Simulation assumptions] --> C[Integer-cent simulator]
```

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

## Project references

- [Financial definitions](docs/DEFINITIONS.md)
- [Architecture and modeling decisions](docs/DECISIONS.md)
- [Power BI notes](docs/powerbi.md)
- [Stage progress and verification record](PROGRESS.md)
