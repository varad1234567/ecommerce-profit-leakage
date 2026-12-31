from pathlib import Path

import pytest

from ai.grounding import verify_numbers
from ai.llm_client import LLMResult
from ai.memo_generator import build_facts, export_memo, generate_memo

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "warehouse.db"


class TextLLM:
    def __init__(self, text): self.text = text; self.calls = []
    def generate(self, system, user):
        self.calls.append((system, user))
        return LLMResult(self.text, "llm", "gemini", "test-model")


def test_real_offline_memo_uses_fact_strings_and_scores_one():
    result = generate_memo(db_path=DB_PATH, engine="sqlite")
    assert result["status"] == "ok"
    assert result["mode"] == "offline_template"
    assert result["grounding"]["grounding_score"] == 1.0
    assert result["grounding"]["flag"] == "green"
    assert "15.0%" in result["memo_markdown"]
    assert result["facts"]["simulator"]["discount_cap_pct"]["raw_value"] == 15.0
    assert all(item["unit"] != "cents" for item in result["facts"]["fact_items"])


def test_no_data_does_not_call_llm_or_divide_by_zero():
    client = TextLLM("unused")
    result = generate_memo({"category": "category-that-does-not-exist"}, client, DB_PATH, "sqlite")
    assert result["status"] == "no_data"
    assert result["mode"] == "offline_template"
    assert client.calls == []


def test_grounding_catches_fake_currency_percent_and_parenthesized_negative():
    facts = {"items": [
        {"key": "real", "raw_value": 1200.0, "unit": "dollars", "display": "$1,200.00"},
        {"key": "rate", "raw_value": 12.3, "unit": "percent", "display": "12.3%"},
    ]}
    result = verify_numbers("Actual $1,200.00 and 12.3%; invented $9,999,999, 47.3%, and ($88,000).", facts)
    assert result["grounding_score"] == 2 / 5
    assert [x["text"] for x in result["unverified"]] == ["$9,999,999", "47.3%", "($88,000)"]
    assert result["flag"] == "amber"


@pytest.mark.parametrize("text,value,unit", [
    ("$1.2M", 1_200_000.0, "dollars"), ("-$1.2M", -1_200_000.0, "dollars"),
    ("($40K)", -40_000.0, "dollars"), ("12.3%", 12.3, "percent"),
    ("-4.5%", -4.5, "percent"), ("1,204 orders", 1204, "count"),
])
def test_suffixes_signs_and_precision(text, value, unit):
    result = verify_numbers(text, {"value": {"key": "expected", "raw_value": value, "unit": unit, "display": text}})
    assert result["grounding_score"] == 1.0


def test_precision_tolerance_and_cents_are_not_compared_to_dollars():
    result = verify_numbers("$1,234.56 12.3%", {"items": [
        {"key": "money", "raw_value": 1234.56, "unit": "dollars", "display": "$1,234.56"},
        {"key": "wrong_unit", "raw_value": 123456, "unit": "cents", "display": "123456 cents"},
        {"key": "pct", "raw_value": 12.31, "unit": "percent", "display": "12.31%"},
    ]})
    assert result["grounding_score"] == 1.0
    assert all(item["fact_key"] != "wrong_unit" for item in result["verified"])


def test_no_figures_returns_none_score():
    assert verify_numbers("No quantified figure here.", {}) == {
        "grounding_score": None, "flag": "no_figures_cited", "verified": [], "unverified": []}


def test_anomaly_count_grounds_and_note_explains_category_grain():
    facts = {"items": [{"key": "anomaly_count", "raw_value": 5, "unit": "count", "display": "5 anomalies"}]}
    assert verify_numbers("There were 5 anomalies.", facts)["grounding_score"] == 1.0
    result = build_facts(db_path=DB_PATH, engine="sqlite", filters={"category": "Electronics"})
    assert "not by category" in result["anomaly_filter_note"]
    assert "does not filter anomaly rows" in result["anomaly_filter_note"]


def test_simulator_percentage_facts_preserve_their_scales():
    facts = build_facts(db_path=DB_PATH, engine="sqlite")
    simulator = facts["simulator"]
    assert simulator["shipping_recovery_rate"]["raw_value"] == 50.0
    assert 1.0 < simulator["margin_after_pct"]["raw_value"] < 1000.0
    discount_spend = next(item["raw_value"] for item in facts["items"] if item["key"] == "discount_amount")
    delta = simulator["delta"]["raw_value"]
    assert simulator["discount_recovery_ratio"]["raw_value"] == pytest.approx(100.0 * delta / discount_spend)
    anomaly_count = next(item for item in facts["items"] if item["key"] == "anomaly_count")
    assert anomaly_count["unit"] == "count"
    assert anomaly_count["display"] == f"{len(facts['ml_anomalies']):,} anomalies"


def test_mocked_llm_fabrication_is_amber_and_script_is_escaped():
    fabricated = generate_memo(llm_client=TextLLM("## Executive Summary\nThe answer is $9,999,999."), db_path=DB_PATH, engine="sqlite")
    assert fabricated["mode"] == "llm"
    assert fabricated["grounding"]["flag"] == "amber"
    assert fabricated["grounding"]["unverified"] == [{"text": "$9,999,999", "value": 9999999.0, "unit": "dollars"}]
    unsafe = generate_memo(llm_client=TextLLM("## Executive Summary\n<script>alert(1)</script>"), db_path=DB_PATH, engine="sqlite")
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in unsafe["memo_html"]
    assert "<script>" not in unsafe["memo_html"]


def test_export_helpers_write_csv_markdown_and_escaped_html(tmp_path):
    result = generate_memo(db_path=DB_PATH, engine="sqlite")
    paths = export_memo(result, tmp_path)
    assert all(Path(path).exists() for path in paths.values())
    assert "key,raw_value,unit,display" in Path(paths["csv"]).read_text(encoding="utf-8")
