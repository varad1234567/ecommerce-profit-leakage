"""Gemini with a deterministic, secret-safe offline fallback."""
from __future__ import annotations

from dataclasses import dataclass
import logging
import os
from pathlib import Path
import time
from typing import Protocol

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=False)
LOGGER = logging.getLogger(__name__)
TIMEOUT_MS = 20_000


@dataclass(frozen=True)
class LLMResult:
    text: str
    mode: str
    provider: str
    model: str | None
    fallback_reason: str | None = None


class LLMClient(Protocol):
    def generate(self, system: str, user: str) -> LLMResult: ...


class OfflineClient:
    def __init__(self, fallback_reason: str | None = None):
        self.fallback_reason = fallback_reason

    def generate(self, system: str, user: str) -> LLMResult:
        del system, user
        return LLMResult("", "offline_template", "offline", None, self.fallback_reason)


def _transient(exc: Exception) -> bool:
    code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if code in {408, 429, 500, 502, 503, 504}:
        return True
    return isinstance(exc, (TimeoutError, ConnectionError)) or "timeout" in type(exc).__name__.casefold()


class GeminiClient:
    def __init__(self, api_key: str, model: str, client=None):
        if not api_key:
            raise ValueError("Gemini API key is required")
        self.model = model
        if client is None:
            from google import genai
            from google.genai import types
            client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=TIMEOUT_MS))
        self._client = client

    def generate(self, system: str, user: str) -> LLMResult:
        last_error: Exception | None = None
        for attempt in range(2):
            try:
                from google.genai import types
                response = self._client.models.generate_content(
                    model=self.model,
                    contents=user,
                    config=types.GenerateContentConfig(system_instruction=system),
                )
                text = getattr(response, "text", None) or ""
                if not text.strip():
                    raise RuntimeError("empty model response")
                return LLMResult(text.strip(), "llm", "gemini", self.model, None)
            except Exception as exc:  # Provider failures become a safe, non-secret fallback.
                last_error = exc
                if attempt == 0 and _transient(exc):
                    time.sleep(0.1)
                    continue
                break
        reason = f"Gemini request failed ({type(last_error).__name__}); used offline template."
        LOGGER.warning("Gemini request failed; falling back to offline template (%s)", type(last_error).__name__)
        return OfflineClient(reason).generate(system, user)


def create_llm_client() -> LLMClient:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return OfflineClient("GEMINI_API_KEY is not configured; used offline template.")
    model = os.getenv("GEMINI_MODEL", "gemini-2.0-flash").strip() or "gemini-2.0-flash"
    try:
        return GeminiClient(api_key, model)
    except Exception as exc:
        LOGGER.warning("Gemini client setup failed (%s); using offline template", type(exc).__name__)
        return OfflineClient(f"Gemini client setup failed ({type(exc).__name__}); used offline template.")
