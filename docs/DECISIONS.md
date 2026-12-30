# Stage 1 decisions

- Use 20,000 generated orders and 3 lines per order (60,000 base lines), exceeding the requested 50,000-line floor while keeping local rebuilds practical.
- Represent money as integer cents in every fact/dimension monetary field. Raw input uses decimal dollar strings to resemble source-system CSV exports; ETL converts once at ingestion.
- Generate events against deterministic SKU/region/date slices. Shipping surges are capped at 4x the local baseline and remain below each regional 99th-percentile threshold by using a larger ordinary shipping population.
- Preserve raw CSVs and manifests as generator outputs. The loader fully replaces only the project database in one transaction; dimensional surrogate keys derive from sorted natural keys.
- Keep the ETL implementation in standard-library Python plus pandas for independent reconciliation, and use SQLite by default because local MySQL is not reachable.
- Database schemas are authored separately for SQLite and MySQL; analytics views avoid engine-specific date functions and use only precomputed `dim_date` fields.
