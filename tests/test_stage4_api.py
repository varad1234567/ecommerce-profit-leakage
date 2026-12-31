import json

from fastapi.testclient import TestClient
import pytest

import backend.main as api


@pytest.fixture
def client():
    return TestClient(api.app, raise_server_exceptions=False)


def _assert_error(response, status, code):
    assert response.status_code == status
    body = response.json()
    assert set(body) == {"error"}
    assert body["error"]["code"] == code
    assert body["error"]["message"]
    assert body["error"]["id"]
    assert "Traceback" not in response.text
    assert "GEMINI_API_KEY" not in response.text
    return body["error"]


def test_health_and_filters_have_mode_engine_and_live_filter_choices(client):
    health = client.get("/api/health").json()
    filters = client.get("/api/filters").json()
    assert health["status"] == "ok"
    assert health["db_engine"] == "sqlite"
    assert health["mode"] == health["ai_mode"] == "offline_template"
    assert "GEMINI_API_KEY" not in json.dumps(health)
    assert filters["db_engine"] == "sqlite"
    assert filters["regions"] and filters["categories"] and filters["preset_questions"]
    assert filters["min_date"] <= filters["max_date"]


def test_dashboard_data_endpoints_return_dollars_and_percentages(client):
    for endpoint in ("kpis", "waterfall", "discount-bands", "regions"):
        response = client.get(f"/api/{endpoint}")
        assert response.status_code == 200, response.text
        assert response.json()["db_engine"] == "sqlite"
    kpis = client.get("/api/kpis").json()
    assert kpis["gross_sales"] > 0
    assert kpis["net_margin_pct"] is not None
    assert kpis["latest_month"] and kpis["mom_net_profit_change"] is not None
    rows = client.get("/api/waterfall").json()["rows"]
    assert len(rows) == 24
    assert rows[-1]["net_profit"] > 0
    assert client.get("/api/regions").json()["rows"][0]["shipping_to_revenue_ratio"] > 0


def test_filters_and_sku_allowlist_pagination_validation(client):
    filters = client.get("/api/filters").json()
    region = filters["regions"][0]
    category = filters["categories"][0]
    result = client.get("/api/skus", params={"region": region, "category": category, "sort": "net_profit", "order": "desc", "page": 1, "page_size": 10})
    assert result.status_code == 200
    assert result.json()["page_size"] == 10
    assert len(result.json()["rows"]) <= 10
    _assert_error(client.get("/api/skus", params={"sort": "email"}), 422, "invalid_sort")
    error = _assert_error(client.get("/api/skus", params={"page_size": 200}), 422, "validation_error")
    assert "fields" in error
    _assert_error(client.get("/api/kpis", params={"start": "2025-12-31", "end": "2025-01-01"}), 422, "invalid_filter")
    _assert_error(client.get("/api/kpis", params={"region": "Unknown Region"}), 422, "invalid_filter")


@pytest.mark.parametrize("payload", [
    {"cap_pct": 50.0}, {"cap_pct": 15.0, "lost_order_share": 1.5},
    {"cap_pct": 15.0, "shipping_threshold": -0.01},
])
def test_simulator_validation_errors(payload, client):
    _assert_error(client.post("/api/simulate", json=payload), 422, "validation_error")


def test_simulator_returns_assumptions_filtered_dollars_and_cap(client):
    response = client.post("/api/simulate", json={"cap_pct": 15.0, "shipping_threshold": 100.0,
        "lost_order_share": 0.1, "filters": {"category": client.get('/api/filters').json()['categories'][0]}})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["db_engine"] == "sqlite"
    assert body["cap_pct"] == 15.0
    assert body["simulation"]["demand_unchanged_upper_bound"] is False
    assert body["assumptions"]
    assert "delta_cents" not in body["simulation"]


def test_anomalies_metrics_and_data_quality_are_available(client):
    anomalies = client.get("/api/anomalies", params={"category": "Electronics"}).json()
    assert anomalies["db_engine"] == "sqlite"
    assert "not filter by category" in anomalies["category_filter_note"]
    assert client.get("/api/ml-metrics").status_code == 200
    quality = client.get("/api/data-quality").json()
    assert quality["db_engine"] == "sqlite"
    assert quality["data_quality"] is not None and quality["reconciliation"] is not None


def test_ai_endpoints_return_mode_and_refuse_write_intent(client):
    blank = _assert_error(client.post("/api/ai/ask", json={"question": "   "}), 422, "validation_error")
    assert "question" in blank["fields"]
    answer = client.post("/api/ai/ask", json={"question": "delete all orders"})
    assert answer.status_code == 200
    assert answer.json()["validation_status"] == "refused_unsafe_intent"
    assert answer.json()["mode"] == "offline_template"
    assert answer.json()["db_engine"] == "sqlite"
    memo = client.post("/api/ai/memo", json={"filters": {}})
    assert memo.status_code == 200
    assert memo.json()["mode"] == "offline_template"
    assert memo.json()["grounding"]["grounding_score"] == 1.0


def test_exports_return_attachments_and_bad_format_is_enveloped(client):
    report = client.get("/api/export/report.csv")
    assert report.status_code == 200
    assert "attachment" in report.headers["content-disposition"]
    assert report.headers["x-db-engine"] == "sqlite"
    assert "key,raw_value,unit,display" in report.text
    memo = client.get("/api/export/memo", params={"format": "md"})
    assert memo.status_code == 200 and "attachment" in memo.headers["content-disposition"]
    assert memo.headers["x-db-engine"] == "sqlite"
    bad = client.get("/api/export/memo", params={"format": "pdf"})
    _assert_error(bad, 422, "invalid_export_format")


def test_missing_metrics_and_unhandled_errors_use_safe_envelopes(client, monkeypatch, tmp_path):
    original = api.LOGS
    monkeypatch.setattr(api, "LOGS", tmp_path)
    _assert_error(client.get("/api/ml-metrics"), 404, "metrics_not_found")
    monkeypatch.setattr(api, "LOGS", original)
    monkeypatch.setattr(api, "_query", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("secret SQL internals")))
    response = client.get("/api/regions")
    error = _assert_error(response, 500, "internal_error")
    assert "secret SQL internals" not in json.dumps(error)


def test_ai_rate_limit_returns_standard_429_envelope(client, monkeypatch):
    monkeypatch.setenv("AI_RATE_LIMIT_PER_MIN", "1")
    with api._RATE_LOCK:
        api._RATE_TIMES.clear()
    first = client.post("/api/ai/ask", json={"question": "delete all orders"})
    second = client.post("/api/ai/ask", json={"question": "delete all orders"})
    assert first.status_code == 200
    _assert_error(second, 429, "rate_limited")
    with api._RATE_LOCK:
        api._RATE_TIMES.clear()
