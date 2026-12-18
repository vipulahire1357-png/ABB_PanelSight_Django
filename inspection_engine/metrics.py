"""Provider-reported usage and engine processing metrics. Missing values stay None."""
from __future__ import annotations

import math
import time
from typing import Any

from pydantic import BaseModel, ConfigDict


def _count(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, int):
        return value if 0 <= value <= 2**63 - 1 else None
    if not math.isfinite(value) or value < 0 or value > 2**63 - 1:
        return None
    return int(value)


class TokenUsage(BaseModel):
    """Token usage exactly as reported by the provider. Never estimated."""
    model_config = ConfigDict(extra="forbid")

    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_input_tokens: int | None = None
    reasoning_tokens: int | None = None
    total_tokens: int | None = None

    @property
    def reported(self) -> bool:
        return any(v is not None for v in self.model_dump().values())

    @classmethod
    def from_provider(cls, data: Any) -> "TokenUsage":
        usage = data.get("usage") if isinstance(data, dict) else None
        if not isinstance(usage, dict):
            return cls()
        prompt = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
        completion = usage.get("completion_tokens_details") or usage.get("output_tokens_details") or {}
        cached = _count(prompt.get("cached_tokens")) if isinstance(prompt, dict) else None
        if cached is None:
            cached = _count(usage.get("cached_tokens", usage.get("cache_read_input_tokens")))
        reasoning = _count(completion.get("reasoning_tokens")) if isinstance(completion, dict) else None
        return cls(
            input_tokens=_count(usage.get("prompt_tokens", usage.get("input_tokens"))),
            output_tokens=_count(usage.get("completion_tokens", usage.get("output_tokens"))),
            cached_input_tokens=cached,
            reasoning_tokens=reasoning,
            total_tokens=_count(usage.get("total_tokens")),
        )


def _add(a: int | None, b: int | None) -> int | None:
    if a is None:
        return b
    if b is None:
        return a
    return a + b


class ProcessingMetrics(BaseModel):
    """Aggregated metrics for one engine operation."""
    model_config = ConfigDict(extra="forbid")

    provider_requests: int = 0
    provider_attempts: int = 0
    provider_retries: int = 0
    cache_hits: int = 0
    cache_misses: int = 0
    deduplicated_requests: int = 0
    request_bytes: int = 0
    image_bytes_sent: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_input_tokens: int | None = None
    reasoning_tokens: int | None = None
    total_tokens: int | None = None
    provider_latency_ms: float = 0.0
    queue_wait_ms: float = 0.0
    validation_ms: float = 0.0
    preprocessing_ms: float = 0.0
    total_ms: float = 0.0
    outbound_width: int | None = None
    outbound_height: int | None = None

    def add_usage(self, usage: TokenUsage) -> None:
        self.input_tokens = _add(self.input_tokens, usage.input_tokens)
        self.output_tokens = _add(self.output_tokens, usage.output_tokens)
        self.cached_input_tokens = _add(self.cached_input_tokens, usage.cached_input_tokens)
        self.reasoning_tokens = _add(self.reasoning_tokens, usage.reasoning_tokens)
        self.total_tokens = _add(self.total_tokens, usage.total_tokens)

    def merge(self, other: "ProcessingMetrics") -> None:
        for name in ("provider_requests", "provider_attempts", "provider_retries", "cache_hits",
                     "cache_misses", "deduplicated_requests", "request_bytes", "image_bytes_sent"):
            setattr(self, name, getattr(self, name) + getattr(other, name))
        for name in ("provider_latency_ms", "queue_wait_ms", "validation_ms", "preprocessing_ms"):
            setattr(self, name, round(getattr(self, name) + getattr(other, name), 3))
        self.add_usage(TokenUsage(
            input_tokens=other.input_tokens, output_tokens=other.output_tokens,
            cached_input_tokens=other.cached_input_tokens, reasoning_tokens=other.reasoning_tokens,
            total_tokens=other.total_tokens))


class Stopwatch:
    def __init__(self) -> None:
        self._start = time.perf_counter()

    def ms(self) -> float:
        return round((time.perf_counter() - self._start) * 1000.0, 3)
