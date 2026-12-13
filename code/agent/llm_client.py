"""Optional LLM/multimodal client with token usage tracking, retries, and structured logging."""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Optional

logger = logging.getLogger("marketing_agent")

# Approximate public Gemini Flash pricing (USD per 1M tokens) when API key is configured
_MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-2.0-flash": (0.10, 0.40),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-1.5-flash": (0.075, 0.30),
}


@dataclass
class TokenUsageTracker:
    """Tracks model calls, input/output tokens, and estimated USD cost across a run."""

    provider: str = "None (Deterministic Engine)"
    model: str = "deterministic-python-v1"
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    errors: int = 0
    per_model: dict[str, dict[str, Any]] = field(default_factory=dict)

    def record(self, model_name: str, input_tok: int, output_tok: int) -> None:
        self.calls += 1
        self.input_tokens += max(0, int(input_tok))
        self.output_tokens += max(0, int(output_tok))
        entry = self.per_model.setdefault(
            model_name, {"calls": 0, "input_tokens": 0, "output_tokens": 0}
        )
        entry["calls"] += 1
        entry["input_tokens"] += max(0, int(input_tok))
        entry["output_tokens"] += max(0, int(output_tok))

    def estimated_cost_usd(self) -> float:
        total = 0.0
        for m_name, stats in self.per_model.items():
            in_rate, out_rate = _MODEL_PRICING_PER_1M.get(m_name, (0.10, 0.40))
            total += (stats["input_tokens"] / 1_000_000.0) * in_rate
            total += (stats["output_tokens"] / 1_000_000.0) * out_rate
        return round(total, 6)

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.input_tokens + self.output_tokens,
            "estimated_cost_usd": self.estimated_cost_usd(),
            "errors": self.errors,
            "per_model": self.per_model,
        }


class OptionalGeminiClient:
    """Safe wrapper around google-generativeai with exponential backoff and token accounting.

    Operates as a no-op returning None when GEMINI_API_KEY / GOOGLE_API_KEY is unset so
    deterministic analytics and verified media inspection run with zero external cost.
    """

    def __init__(self, model_name: str = "gemini-2.0-flash", max_retries: int = 3) -> None:
        self.model_name = model_name
        self.max_retries = max_retries
        self.api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        self.tracker = TokenUsageTracker()
        self._model: Any = None
        if self.api_key:
            try:
                import google.generativeai as genai  # type: ignore

                genai.configure(api_key=self.api_key)
                self._model = genai.GenerativeModel(model_name)
                self.tracker.provider = "Google Gemini (google-generativeai)"
                self.tracker.model = model_name
            except Exception as exc:
                logger.warning("Failed to initialize Gemini client; falling back to deterministic mode: %s", exc)
                self._model = None

    @property
    def enabled(self) -> bool:
        return self._model is not None

    def generate_text(self, prompt: str) -> Optional[str]:
        if not self.enabled:
            return None
        delay = 1.0
        for attempt in range(1, self.max_retries + 1):
            try:
                resp = self._model.generate_content(prompt)
                usage = getattr(resp, "usage_metadata", None)
                in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
                out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
                self.tracker.record(self.model_name, in_tok, out_tok)
                return getattr(resp, "text", None)
            except Exception as exc:
                self.tracker.errors += 1
                logger.warning("Gemini API attempt %d/%d failed: %s", attempt, self.max_retries, exc)
                if attempt < self.max_retries:
                    time.sleep(delay)
                    delay *= 2.0
        return None
