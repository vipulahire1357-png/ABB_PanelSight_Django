"""Provider abstraction. A provider performs exactly one HTTP attempt per ``send`` call.

Retries, backoff, concurrency, deadlines, budgets and de-duplication live in
``inspection_engine.orchestration.InferenceScheduler`` so they can never be multiplied
across layers.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from ..coordinates import ProviderBoxConvention
from ..metrics import TokenUsage


@dataclass(frozen=True)
class ProviderImage:
    data: bytes = field(repr=False)
    mime_type: str
    width: int
    height: int
    filename: str = "image.png"


@dataclass(frozen=True)
class ProviderRequest:
    operation: str                 # "primary" | "targeted_ocr" | "presence"
    system: str
    static_prefix: str             # version-controlled static instructions (cache-friendly)
    dynamic_suffix: str            # request-specific text, placed after the static prefix
    images: tuple[ProviderImage, ...]
    json_schema: dict[str, Any] | None
    schema_name: str
    max_output_tokens: int


@dataclass(frozen=True)
class ProviderCapabilities:
    """Declared capability status: "verified_reference", "unverified" or "unavailable"."""
    json_object: str = "unavailable"
    json_schema: str = "unavailable"
    reasoning_effort: str = "unavailable"
    implicit_cache_metrics: str = "unavailable"
    explicit_context_cache: str = "unavailable"
    image_input: str = "unavailable"
    usage_reporting: str = "unavailable"


@dataclass
class ProviderResponse:
    text: str
    finish_reason: str | None
    usage: TokenUsage
    latency_s: float
    status_code: int
    request_bytes: int
    image_bytes: int
    model_reported: str | None = None
    response_format_mode: str | None = None


@runtime_checkable
class InferenceProvider(Protocol):
    name: str
    model: str | None
    box_convention: ProviderBoxConvention
    capabilities: ProviderCapabilities
    endpoint_host: str | None
    response_format_mode: str | None

    async def start(self) -> None:
        ...

    async def aclose(self) -> None:
        ...

    async def send(self, request: ProviderRequest, *, timeout_s: float) -> ProviderResponse:
        ...

    def secrets(self) -> list[str]:
        ...
