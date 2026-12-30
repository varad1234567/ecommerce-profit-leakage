# E-Commerce Profit Leakage & Margin Recovery

Stage 1 builds seeded source CSVs, loads a transactional SQLite star schema, creates five portable analytics views, exports them for Power BI, and reconciles the integer-cent totals.

## Windows setup

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
```

Set `DB_ENGINE=sqlite` in the environment or `.env` (SQLite is the Stage 1 default). The generator uses seed 42. Run the Stage 1 pipeline from this directory:

```powershell
py -m etl.generate_data
py -m etl.pipeline
py -m etl.pipeline
py -m etl.reconcile
py -m pytest -q
```

Generated raw CSVs and audit outputs are intentionally ignored by Git. See `docs/DEFINITIONS.md`, `docs/DECISIONS.md`, and `docs/powerbi.md` for accounting and reporting details.
