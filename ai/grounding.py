"""Numerical existence checks between memo text and dollar/percent/count facts."""
from __future__ import annotations

import math
import re
from typing import Any

_NUM = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_CURRENCY = re.compile(rf"(?P<text>\(\s*-?\$\s*{_NUM}(?:\s*[KMB])?\s*\)|-?\$\s*{_NUM}(?:\s*[KMB])?)", re.I)
_PERCENT = re.compile(rf"(?P<text>-?{_NUM}\s*[KMB]?\s*%)", re.I)
_COUNT = re.compile(r"(?P<text>(?<![\w.$%])-?(?:\d{1,3}(?:,\d{3})+|\d+)\s+(?:orders?|lines?|customers?|items?|units?|rows?|skus?|anomalies)\b)", re.I)
_SCALE = {"": 1.0, "K": 1_000.0, "M": 1_000_000.0, "B": 1_000_000_000.0}


def _number(text: str, unit: str) -> tuple[float, float]:
    raw = text.strip()
    if unit == "count":
        raw = re.sub(r"\s+(?:orders?|lines?|customers?|items?|units?|rows?|skus?|anomalies)\s*$", "", raw, flags=re.I)
    negative = raw.startswith("(")
    if negative:
        raw = raw[1:-1].strip()
    if raw.startswith("-"):
        negative = True
        raw = raw[1:].lstrip()
    raw = raw.replace("$", "").replace("%", "").strip()
    suffix_match = re.search(r"([KMB])\s*$", raw, re.I)
    suffix = suffix_match.group(1).upper() if suffix_match else ""
    numeric = raw[:suffix_match.start()].strip() if suffix_match else raw
    decimals = len(numeric.partition(".")[2]) if "." in numeric else 0
    precision = (10.0 ** (-decimals)) * _SCALE[suffix]
    value = float(numeric.replace(",", "")) * _SCALE[suffix]
    if negative: value = -value
    return value, precision


def _fact_items(facts: Any):
    if isinstance(facts, dict):
        if {"raw_value", "unit"}.issubset(facts):
            yield facts
        for value in facts.values():
            yield from _fact_items(value)
    elif isinstance(facts, list):
        for value in facts:
            yield from _fact_items(value)


def verify_numbers(memo_text: str, facts: dict) -> dict:
    candidates: list[dict] = []
    for kind, regex, unit in (("currency", _CURRENCY, "dollars"), ("percent", _PERCENT, "percent"), ("count", _COUNT, "count")):
        for match in regex.finditer(memo_text):
            if any(match.start() < end and match.end() > start for start, end in ((x["start"], x["end"]) for x in candidates)):
                continue
            value, precision = _number(match.group("text"), unit)
            candidates.append({"text": match.group("text"), "unit": unit, "value": value,
                               "precision": precision, "start": match.start(), "end": match.end()})
    candidates.sort(key=lambda item: item["start"])
    source = [item for item in _fact_items(facts) if isinstance(item.get("raw_value"), (int, float)) and
              math.isfinite(float(item["raw_value"]))]
    verified, unverified = [], []
    for number in candidates:
        match = None
        for fact in source:
            if fact["unit"] != number["unit"]:
                continue
            raw = float(fact["raw_value"])
            tolerance = max(0.005 * abs(raw), 0.5 * number["precision"])
            if abs(number["value"] - raw) <= tolerance:
                match = fact
                break
        item = {"text": number["text"], "value": number["value"], "unit": number["unit"]}
        if match is None:
            unverified.append(item)
        else:
            verified.append({**item, "fact_key": match.get("key")})
    if not candidates:
        return {"grounding_score": None, "flag": "no_figures_cited", "verified": [], "unverified": []}
    score = len(verified) / len(candidates)
    return {"grounding_score": score, "flag": "green" if score == 1.0 else "amber",
            "verified": verified, "unverified": unverified}
