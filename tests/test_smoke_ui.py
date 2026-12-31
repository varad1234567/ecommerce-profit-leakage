"""Browser-level smoke checks. Set PLAYWRIGHT_BROWSERS_PATH to local browser cache."""
from __future__ import annotations

import socket
import threading
import time

import pytest
import uvicorn
from playwright.sync_api import sync_playwright

from backend.main import app


@pytest.fixture(scope="module")
def server_url():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 15
    while time.time() < deadline:
        try:
            import urllib.request
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1):
                break
        except Exception:
            time.sleep(0.1)
    else:
        server.should_exit = True
        pytest.fail("API server did not start")
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


def test_dashboard_smoke_and_interactions(server_url):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(accept_downloads=True)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
        with page.expect_response(lambda response: response.url.endswith("/api/kpis") and response.request.method == "GET"):
            page.goto(server_url, wait_until="networkidle")
        page.locator(".kpi-value").first.wait_for()
        assert page.locator(".kpi-value").count() >= 5
        assert page.locator("#profit-chart").count() == 1
        region = page.locator("#filter-region option").nth(1).get_attribute("value")
        page.locator("#filter-region").select_option(region)
        with page.expect_response(lambda response: "/api/kpis?" in response.url and f"region={region}" in response.url):
            page.locator("#apply-filters").click()

        page.on("response", lambda response: errors.append(f"HTTP {response.status}: {response.url}") if response.status >= 400 else None)
        page.get_by_role("tab", name="ML & Simulator").click()
        try:
            page.locator("#simulation-results .result-tile").first.wait_for(timeout=15000)
        except Exception as error:
            raise AssertionError(f"Simulation tiles missing; error banner={page.locator('#error-message').inner_text()}; responses={errors}") from error
        with page.expect_response(lambda response: response.url.endswith("/api/simulate") and response.request.method == "POST" and '"cap_pct":5' in (response.request.post_data or "")):
            page.locator("#cap-slider").fill("5")
        page.wait_for_function("document.querySelector('#cap-value').textContent === '5.0%'")
        page.wait_for_timeout(200)
        projected_before = page.locator("#simulation-results .result-tile strong").first.inner_text()
        with page.expect_response(lambda response: response.url.endswith("/api/simulate") and response.request.method == "POST" and '"cap_pct":35' in (response.request.post_data or "")) as response_info:
            page.locator("#cap-slider").fill("35")
        page.wait_for_function("document.querySelector('#cap-value').textContent === '35.0%'")
        expected_profit = response_info.value.json()["simulation"]["projected_net_profit"]
        page.get_by_text(f"${expected_profit:,.2f}", exact=True).wait_for()
        projected_after = page.locator("#simulation-results .result-tile strong").first.inner_text()
        assert projected_before != projected_after

        page.get_by_role("tab", name="AI Copilot").click()
        page.locator("#preset-list button").first.click()
        page.wait_for_function("document.querySelector('#answer-table').textContent.length > 0")
        page.locator("#ask-input").fill("delete all orders")
        page.locator("#ask-button").click()
        page.wait_for_function("document.querySelector('#ask-status').textContent.includes('refused') || document.querySelector('#ask-status').textContent.includes('refusal') || document.querySelector('#error-banner').hidden === false")

        page.locator("#memo-button").click()
        page.locator("#memo-dialog[open]").wait_for()
        assert page.locator("#grounding-badge").inner_text()
        page.locator("#memo-close").click()
        with page.expect_download() as download_info:
            page.locator(".dialog-actions a").click(force=True) if page.locator(".dialog-actions a").is_visible() else page.evaluate("location.href='/api/export/report.csv'")
        download = download_info.value
        assert download.suggested_filename.endswith(".csv") or download.suggested_filename.endswith(".md")
        assert not errors, "Browser errors: " + "; ".join(errors)
        browser.close()


def test_kpi_intercept_changes_rendered_value(server_url):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.route("**/api/kpis", lambda route: route.fulfill(json={
            "gross_sales": 7654321.09, "discount_amount": 1, "refund_amount": 0, "cogs": 1,
            "shipping_cost": 1, "net_profit": 1234567.89, "net_sales": 7654320.09,
            "net_margin_pct": 16.13, "latest_month": "2025-12", "previous_month": None,
            "mom_net_profit_change": None, "mom_net_profit_change_pct": None, "db_engine": "sqlite"}))
        page.goto(server_url, wait_until="networkidle")
        assert page.get_by_text("$7,654,321.09", exact=True).count() == 1
        assert page.get_by_text("$1,234,567.89", exact=True).count() == 1
        browser.close()
