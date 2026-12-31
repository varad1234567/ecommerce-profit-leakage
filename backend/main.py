"""FastAPI read-only analytics, simulation, and AI endpoints."""
from __future__ import annotations

from collections import defaultdict, deque
from datetime import date, datetime, timedelta, timezone
import csv
import io
import json
import logging
import os
from pathlib import Path
import threading
import time
import uuid
from typing import Any

import pandas as pd
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ai.llm_client import GeminiClient, create_llm_client
from ai.memo_generator import build_facts, export_memo, generate_memo
from ai.nl_to_sql import PRESET_QUESTIONS, run_question
from ai.simulator import simulate_margin_recovery
from .db import ROOT, close_read_only, connect_read_only, current_engine, select_rows

LOGGER = logging.getLogger("ecommerce_profit_api")
LOGS = ROOT / "logs"
DB_PATH = ROOT / "data" / "warehouse.db"
FRONTEND = ROOT / "frontend"


class DataEnvelope(BaseModel):
    model_config = ConfigDict(extra="allow")
    db_engine: str


class AIEnvelope(DataEnvelope):
    mode: str


class ErrorDetail(BaseModel):
    code: str
    message: str
    id: str
    fields: dict[str, str] | None = None


class ErrorEnvelope(BaseModel):
    error: ErrorDetail


class FilterInput(BaseModel):
    start: date | None = None
    end: date | None = None
    region: str | None = None
    category: str | None = None

    @model_validator(mode="after")
    def validate_dates(self):
        if self.start and self.end and self.start > self.end:
            raise ValueError("start must be on or before end")
        return self


class SimulationInput(BaseModel):
    cap_pct: float = Field(ge=5.0, le=35.0)
    shipping_threshold: float | None = Field(default=None, ge=0.0)
    lost_order_share: float = Field(default=0.0, ge=0.0, le=1.0)
    filters: FilterInput = Field(default_factory=FilterInput)


class AskInput(BaseModel):
    question: str = Field(min_length=1, max_length=2000)

    @field_validator("question")
    @classmethod
    def trim_question(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("question must not be blank")
        return value.strip()


class MemoInput(BaseModel):
    filters: FilterInput = Field(default_factory=FilterInput)


class HealthOutput(BaseModel):
    status: str
    db_engine: str
    ai_mode: str
    mode: str
    provider: str
    model: str | None


def _error(code: str, message: str, status: int, fields: dict[str, str] | None = None) -> JSONResponse:
    envelope = ErrorEnvelope(error=ErrorDetail(code=code, message=message, id=str(uuid.uuid4()), fields=fields))
    return JSONResponse(status_code=status, content=envelope.model_dump(exclude_none=True))


app = FastAPI(title="E-Commerce Profit Leakage & Margin Recovery", version="4.0.0")


@app.exception_handler(RequestValidationError)
async def request_validation_handler(request: Request, exc: RequestValidationError):
    fields: dict[str, str] = {}
    for error in exc.errors():
        key = ".".join(str(part) for part in error.get("loc", ()) if part not in {"body", "query", "path"}) or "request"
        fields[key] = str(error.get("msg", "Invalid value"))
    return _error("validation_error", "Request validation failed.", 422, fields)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    detail = exc.detail
    if isinstance(detail, dict):
        return _error(str(detail.get("code", "request_error")), str(detail.get("message", "The request could not be completed.")),
                      exc.status_code, detail.get("fields"))
    code = {404: "not_found", 429: "rate_limited", 422: "validation_error"}.get(exc.status_code, "request_error")
    message = str(detail) if exc.status_code < 500 else "The request could not be completed."
    return _error(code, message, exc.status_code)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    error_id = str(uuid.uuid4())
    LOGGER.exception("Unhandled API exception id=%s type=%s", error_id, type(exc).__name__)
    envelope = ErrorEnvelope(error=ErrorDetail(code="internal_error", message="An unexpected server error occurred.", id=error_id))
    return JSONResponse(status_code=500, content=envelope.model_dump(exclude_none=True))


def _engine() -> str:
    try:
        return current_engine()
    except ValueError:
        raise HTTPException(503, detail={"code": "database_configuration_error", "message": "Database configuration is invalid."})


def _query(sql: str, params: list | tuple = ()) -> tuple[list[str], list[dict]]:
    engine = _engine()
    connection, _ = connect_read_only(engine, DB_PATH)
    try:
        return select_rows(connection, engine, sql, params)
    finally:
        close_read_only(connection, engine)


def _placeholder(engine: str) -> str:
    return "?" if engine == "sqlite" else "%s"


def _valid_filter_values() -> tuple[set[str], set[str]]:
    _, regions = _query("SELECT DISTINCT region FROM vw_sales_enriched ORDER BY region")
    _, categories = _query("SELECT DISTINCT category FROM vw_sales_enriched ORDER BY category")
    return ({str(row["region"]) for row in regions}, {str(row["category"]) for row in categories})


def _validate_filter_values(filters: FilterInput) -> FilterInput:
    if filters.region is None and filters.category is None:
        return filters
    regions, categories = _valid_filter_values()
    fields = {}
    if filters.region is not None and filters.region not in regions:
        fields["region"] = "Unknown region. Choose a value returned by /api/filters."
    if filters.category is not None and filters.category not in categories:
        fields["category"] = "Unknown category. Choose a value returned by /api/filters."
    if fields:
        raise HTTPException(422, detail={"code": "invalid_filter", "message": "One or more filters are invalid.", "fields": fields})
    return filters


def _filter_dependency(start: date | None = Query(None), end: date | None = Query(None),
                       region: str | None = Query(None), category: str | None = Query(None)) -> FilterInput:
    if start and end and start > end:
        raise HTTPException(422, detail={"code": "invalid_filter", "message": "One or more filters are invalid.",
            "fields": {"start": "start must be on or before end"}})
    return _validate_filter_values(FilterInput(start=start, end=end, region=region, category=category))


def _filters_dict(filters: FilterInput) -> dict:
    return {key: value.isoformat() if isinstance(value, date) else value
            for key, value in filters.model_dump().items() if value is not None}


def _where(filters: FilterInput, alias: str = "") -> tuple[str, list]:
    engine = _engine()
    clauses, params = [], []
    p = _placeholder(engine)
    for name, column, op in (("start", "order_date", ">="), ("end", "order_date", "<="),
                             ("region", "region", "="), ("category", "category", "=")):
        value = getattr(filters, name)
        if value is not None:
            clauses.append(f"{alias}{column} {op} {p}")
            params.append(value.isoformat() if isinstance(value, date) else value)
    return (" WHERE " + " AND ".join(clauses) if clauses else "", params)


def _money(cents: int | float | None) -> float | None:
    return round(float(cents or 0) / 100.0, 2) if cents is not None else None


def _percent(numerator: int | float | None, denominator: int | float | None) -> float | None:
    return round(100.0 * float(numerator or 0) / float(denominator), 2) if denominator else None


def _waterfall(filters: FilterInput) -> list[dict]:
    where, params = _where(filters)
    _, rows = _query(
        "SELECT year_month, SUM(gross_sales) AS gross_sales, SUM(discount_amount) AS discount_amount, "
        "SUM(refund_amount) AS refund_amount, SUM(cogs) AS cogs, SUM(shipping_cost) AS shipping_cost, "
        "SUM(net_profit) AS net_profit FROM vw_sales_enriched" + where + " GROUP BY year_month ORDER BY year_month", params)
    result = []
    prior = None
    for row in rows:
        net_sales = int(row["gross_sales"] or 0) - int(row["discount_amount"] or 0)
        profit = int(row["net_profit"] or 0)
        delta = profit - int(prior["net_profit"] or 0) if prior else None
        result.append({"year_month": row["year_month"], "gross_sales": _money(row["gross_sales"]),
            "discount_amount": _money(row["discount_amount"]), "refund_amount": _money(row["refund_amount"]),
            "cogs": _money(row["cogs"]), "shipping_cost": _money(row["shipping_cost"]),
            "net_profit": _money(profit), "net_margin_pct": _percent(profit, net_sales),
            "mom_net_profit_change": _money(delta) if delta is not None else None})
        prior = row
    return result


def _month_before(year_month: str) -> str:
    year, month = (int(part) for part in year_month.split("-"))
    if month == 1: return f"{year-1:04d}-12"
    return f"{year:04d}-{month-1:02d}"


def _monthly_for_kpi(filters: FilterInput, month: str) -> dict | None:
    engine = _engine()
    year, mon = (int(part) for part in month.split("-"))
    start = date(year, mon, 1)
    next_start = date(year + (mon == 12), 1 if mon == 12 else mon + 1, 1)
    clauses, params = [f"order_date >= {_placeholder(engine)}", f"order_date < {_placeholder(engine)}"], [start.isoformat(), next_start.isoformat()]
    for name, column in (("region", "region"), ("category", "category")):
        value = getattr(filters, name)
        if value is not None:
            clauses.append(f"{column} = {_placeholder(engine)}")
            params.append(value)
    _, rows = _query("SELECT SUM(net_profit) AS net_profit FROM vw_sales_enriched WHERE " + " AND ".join(clauses), params)
    if not rows or rows[0]["net_profit"] is None: return None
    return {"year_month": month, "net_profit": int(rows[0]["net_profit"])}


def _rate_limit(request: Request):
    limit = max(1, int(os.getenv("AI_RATE_LIMIT_PER_MIN", "30")))
    key = request.client.host if request.client else "unknown"
    now = time.monotonic()
    with _RATE_LOCK:
        recent = _RATE_TIMES[key]
        while recent and recent[0] <= now - 60.0: recent.popleft()
        if len(recent) >= limit:
            raise HTTPException(429, detail={"code": "rate_limited", "message": "AI request limit reached. Try again in a minute."})
        recent.append(now)


_RATE_TIMES: dict[str, deque] = defaultdict(deque)
_RATE_LOCK = threading.Lock()


@app.get("/api/health", response_model=HealthOutput)
def health():
    client = create_llm_client()
    live = isinstance(client, GeminiClient)
    mode = "llm" if live else "offline_template"
    return {"status": "ok", "db_engine": _engine(), "ai_mode": mode, "mode": mode,
            "provider": "gemini" if live else "offline", "model": client.model if live else None}


@app.get("/api/filters", response_model=DataEnvelope)
def filters():
    engine = _engine()
    # Distinct lists and date bounds are intentionally independent of any active filter.
    regions, categories = _valid_filter_values()
    _, dates = _query("SELECT MIN(order_date) AS min_date, MAX(order_date) AS max_date FROM vw_sales_enriched")
    return {"db_engine": engine, "regions": sorted(regions), "categories": sorted(categories),
            "min_date": dates[0]["min_date"], "max_date": dates[0]["max_date"], "preset_questions": PRESET_QUESTIONS}


@app.get("/api/kpis", response_model=DataEnvelope)
def kpis(filters: FilterInput = Depends(_filter_dependency)):
    rows = _waterfall(filters)
    sums = {key: sum(float(row[key] or 0) for row in rows) for key in
            ("gross_sales", "discount_amount", "refund_amount", "cogs", "shipping_cost", "net_profit")}
    gross_cents = round(sums["gross_sales"] * 100)
    discount_cents = round(sums["discount_amount"] * 100)
    profit_cents = round(sums["net_profit"] * 100)
    latest = rows[-1] if rows else None
    previous = _monthly_for_kpi(filters, _month_before(latest["year_month"])) if latest else None
    delta = int(round(float(latest["net_profit"]) * 100)) - int(previous["net_profit"]) if latest and previous else None
    previous_profit = int(previous["net_profit"]) if previous else None
    return {"db_engine": _engine(), **sums, "net_sales": round(sums["gross_sales"] - sums["discount_amount"], 2),
            "net_margin_pct": _percent(profit_cents, gross_cents - discount_cents),
            "latest_month": latest["year_month"] if latest else None,
            "previous_month": previous["year_month"] if previous else None,
            "mom_net_profit_change": _money(delta) if delta is not None else None,
            "mom_net_profit_change_pct": round(100.0 * delta / previous_profit, 2) if delta is not None and previous_profit else None,
            "mom_note": "Month-over-month compares the latest month in the filtered range with the immediately preceding calendar month."}


@app.get("/api/waterfall", response_model=DataEnvelope)
def waterfall(filters: FilterInput = Depends(_filter_dependency)):
    return {"db_engine": _engine(), "rows": _waterfall(filters)}


@app.get("/api/discount-bands", response_model=DataEnvelope)
def discount_bands(filters: FilterInput = Depends(_filter_dependency)):
    where, params = _where(filters)
    _, rows = _query("SELECT CASE WHEN discount_amount=0 THEN '0%' WHEN discount_amount*10<=gross_sales THEN '1-10%' "
        "WHEN discount_amount*5<=gross_sales THEN '11-20%' ELSE '21%+' END AS discount_band, COUNT(*) AS line_count, "
        "COUNT(DISTINCT order_id) AS distinct_orders, SUM(gross_sales) AS gross_sales, SUM(discount_amount) AS discount_amount, "
        "SUM(net_profit) AS net_profit FROM vw_sales_enriched" + where + " GROUP BY discount_band", params)
    ordering = {"0%": 0, "1-10%": 1, "11-20%": 2, "21%+": 3}
    result = [{"discount_band": row["discount_band"], "line_count": row["line_count"], "distinct_orders": row["distinct_orders"],
               "gross_sales": _money(row["gross_sales"]), "discount_amount": _money(row["discount_amount"]),
               "net_profit": _money(row["net_profit"]),
               "net_margin_pct": _percent(row["net_profit"], int(row["gross_sales"] or 0) - int(row["discount_amount"] or 0))}
              for row in rows]
    result.sort(key=lambda row: ordering.get(row["discount_band"], 9))
    return {"db_engine": _engine(), "rows": result}


@app.get("/api/regions", response_model=DataEnvelope)
def regions(filters: FilterInput = Depends(_filter_dependency)):
    where, params = _where(filters)
    _, rows = _query("SELECT region, SUM(gross_sales) AS gross_sales, SUM(discount_amount) AS discount_amount, "
        "SUM(shipping_cost) AS shipping_cost, SUM(net_profit) AS net_profit FROM vw_sales_enriched" + where + " GROUP BY region ORDER BY region", params)
    result = [{"region": row["region"], "gross_sales": _money(row["gross_sales"]),
        "discount_amount": _money(row["discount_amount"]), "shipping_cost": _money(row["shipping_cost"]),
        "net_profit": _money(row["net_profit"]),
        "shipping_to_revenue_ratio": _percent(row["shipping_cost"], int(row["gross_sales"] or 0) - int(row["discount_amount"] or 0)),
        "net_margin_pct": _percent(row["net_profit"], int(row["gross_sales"] or 0) - int(row["discount_amount"] or 0))} for row in rows]
    return {"db_engine": _engine(), "rows": result}


SKU_SORTS = {"sku": "sku", "category": "category", "product_name": "product_name", "units_sold": "units_sold",
             "gross_sales": "gross_sales", "discount_amount": "discount_amount", "net_profit": "net_profit",
             "net_margin_pct": "net_margin_pct", "return_rate": "return_rate"}


@app.get("/api/skus", response_model=DataEnvelope)
def skus(filters: FilterInput = Depends(_filter_dependency), search: str = Query("", max_length=100),
         sort: str = Query("net_profit"), order: str = Query("asc"), page: int = Query(1, ge=1),
         page_size: int = Query(25, ge=1, le=100)):
    if sort not in SKU_SORTS:
        raise HTTPException(422, detail={"code": "invalid_sort", "message": "Unknown SKU sort column.", "fields": {"sort": "Choose an allowlisted sort column."}})
    if order.casefold() not in {"asc", "desc"}:
        raise HTTPException(422, detail={"code": "invalid_order", "message": "Order must be asc or desc.", "fields": {"order": "Use asc or desc."}})
    where, params = _where(filters)
    engine = _engine()
    p = _placeholder(engine)
    if search.strip():
        where += (" AND " if where else " WHERE ") + f"(sku LIKE {p} OR product_name LIKE {p} OR category LIKE {p})"
        params.extend([f"%{search.strip()}%"] * 3)
    base = ("SELECT sku, product_name, category, SUM(quantity) AS units_sold, SUM(gross_sales) AS gross_sales, "
            "SUM(discount_amount) AS discount_amount, SUM(net_profit) AS net_profit, SUM(returned_qty) AS returned_qty "
            "FROM vw_sales_enriched" + where + " GROUP BY sku, product_name, category")
    _, count_rows = _query("SELECT COUNT(*) AS total FROM (" + base + ") sku_totals", params)
    offset = (page - 1) * page_size
    order_sql = "DESC" if order.casefold() == "desc" else "ASC"
    _, rows = _query("SELECT *, 1.0*net_profit/NULLIF(gross_sales-discount_amount,0) AS net_margin_pct, "
        "1.0*returned_qty/NULLIF(units_sold,0) AS return_rate FROM (" + base + f") q ORDER BY {SKU_SORTS[sort]} {order_sql} LIMIT {p} OFFSET {p}",
        [*params, page_size, offset])
    result = []
    for row in rows:
        row = dict(row)
        row["gross_sales"] = _money(row["gross_sales"]); row["discount_amount"] = _money(row["discount_amount"])
        row["net_profit"] = _money(row["net_profit"]); row["net_margin_pct"] = round(float(row["net_margin_pct"] or 0) * 100.0, 2)
        row["return_rate"] = round(float(row["return_rate"] or 0) * 100.0, 2)
        result.append(row)
    return {"db_engine": engine, "rows": result, "total": int(count_rows[0]["total"]), "page": page, "page_size": page_size,
            "sort": sort, "order": order.casefold()}


@app.get("/api/anomalies", response_model=DataEnvelope)
def anomalies(filters: FilterInput = Depends(_filter_dependency)):
    engine = _engine(); p = _placeholder(engine)
    clauses, params = [], []
    if filters.start: clauses.append(f"event_date >= {p}"); params.append(filters.start.isoformat())
    if filters.end: clauses.append(f"event_date <= {p}"); params.append(filters.end.isoformat())
    if filters.region: clauses.append(f"primary_region = {p}"); params.append(filters.region)
    sql = "SELECT sku, event_date, primary_region, score, drivers_json, model_version FROM ml_anomalies"
    if clauses: sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY score DESC, event_date DESC"
    _, rows = _query(sql, params)
    for row in rows:
        try: row["drivers"] = json.loads(row.pop("drivers_json"))
        except (TypeError, json.JSONDecodeError): row["drivers"] = []; row.pop("drivers_json", None)
    note = "Anomalies are SKU/day/primary-region grain and do not filter by category." if filters.category else None
    return {"db_engine": engine, "rows": rows, "category_filter_note": note}


@app.get("/api/ml-metrics", response_model=DataEnvelope)
def ml_metrics():
    path = LOGS / "ml_metrics.json"
    if not path.exists(): raise HTTPException(404, detail={"code": "metrics_not_found", "message": "ML metrics are not available."})
    return {"db_engine": _engine(), "metrics": json.loads(path.read_text(encoding="utf-8"))}


@app.post("/api/simulate", response_model=DataEnvelope)
def simulate(payload: SimulationInput):
    filters = _validate_filter_values(payload.filters)
    where, params = _where(filters)
    _, columns_rows = _query("SELECT order_id, gross_sales, discount_amount, shipping_cost, net_profit FROM vw_sales_enriched" + where, params)
    engine = _engine(); p = _placeholder(engine)
    _, order_rows = _query("SELECT order_id, SUM(gross_sales) AS gross_sales FROM vw_sales_enriched GROUP BY order_id")
    lookup = {str(row["order_id"]): int(row["gross_sales"]) for row in order_rows}
    values = simulate_margin_recovery(pd.DataFrame(columns_rows, columns=["order_id", "gross_sales", "discount_amount", "shipping_cost", "net_profit"]),
                                      lookup, payload.cap_pct, payload.shipping_threshold, payload.lost_order_share)
    values = {key: value for key, value in values.items() if not key.endswith("_cents")}
    return {"db_engine": engine, "filters": _filters_dict(filters), "cap_pct": payload.cap_pct,
            "shipping_threshold": payload.shipping_threshold, "lost_order_share": payload.lost_order_share,
            "simulation": values, "assumptions": values["assumptions"]}


@app.post("/api/ai/ask", response_model=AIEnvelope)
def ai_ask(payload: AskInput, request: Request, _: None = Depends(_rate_limit)):
    result = run_question(payload.question, engine=_engine())
    return {**result, "db_engine": _engine(), "mode": result.get("mode", "offline_template")}


@app.post("/api/ai/memo", response_model=AIEnvelope)
def ai_memo(payload: MemoInput, request: Request, _: None = Depends(_rate_limit)):
    filters = FilterInput(start=payload.filters.start, end=payload.filters.end, region=payload.filters.region, category=payload.filters.category)
    _validate_filter_values(filters)
    result = generate_memo(_filters_dict(filters), engine=_engine())
    return {**result, "db_engine": _engine(), "mode": result.get("mode", "offline_template")}


def _report_csv(filters: FilterInput) -> str:
    facts = build_facts(_filters_dict(filters), engine=_engine())
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=["key", "raw_value", "unit", "display"])
    writer.writeheader()
    for item in facts.get("fact_items", []): writer.writerow({k: item.get(k) for k in writer.fieldnames})
    return output.getvalue()


@app.get("/api/export/report.csv")
def export_report(filters: FilterInput = Depends(_filter_dependency)):
    return Response(_report_csv(filters), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="profit-leakage-report.csv"', "X-DB-Engine": _engine()})


@app.get("/api/export/memo")
def export_memo(format: str = Query("md"), filters: FilterInput = Depends(_filter_dependency)):
    if format not in {"md", "html"}:
        raise HTTPException(422, detail={"code": "invalid_export_format", "message": "Format must be md or html.", "fields": {"format": "Use md or html."}})
    result = generate_memo(_filters_dict(filters), engine=_engine())
    if format == "md":
        return Response(result["memo_markdown"], media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="margin-recovery-memo.md"', "X-DB-Engine": _engine()})
    return Response(result["memo_html"], media_type="text/html; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="margin-recovery-memo.html"', "X-DB-Engine": _engine()})


@app.get("/api/data-quality", response_model=DataEnvelope)
def data_quality():
    def read_json(name: str):
        path = LOGS / name
        if not path.exists(): return None
        return json.loads(path.read_text(encoding="utf-8"))
    return {"db_engine": _engine(), "data_quality": read_json("data_quality_summary.json"),
            "reconciliation": read_json("reconciliation.json")}


if FRONTEND.exists():
    app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="frontend")
