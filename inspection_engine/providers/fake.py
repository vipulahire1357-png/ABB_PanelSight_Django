"""Deterministic offline provider for tests, examples and the benchmark harness.

It never performs network I/O. Responses are produced by a user-supplied ``responder``
callable ``(request) -> str | dict | Exception`` and an optional simulated latency.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, Callable

from ..coordinates import ProviderBoxConvention
from ..metrics import TokenUsage
from .base import ProviderCapabilities, ProviderRequest, ProviderResponse

Responder = Callable[[ProviderRequest], Any]


class FakeProvider:
    name = "fake"
    capabilities = ProviderCapabilities(json_object="verified_reference", usage_reporting="verified_reference",
                                        image_input="verified_reference")

    def __init__(self, responder: Responder, *, latency_s: float = 0.0, model: str = "fake-model",
                 usage: dict[str, int] | None = None, box_convention: ProviderBoxConvention | None = None):
        self._responder = responder
        self.latency_s = latency_s
        self.model = model
        self.box_convention = box_convention or ProviderBoxConvention()
        self.endpoint_host = None
        self.response_format_mode = "json_object"
        self.usage = usage
        self.requests: list[ProviderRequest] = []
        self.in_flight = 0
        self.max_in_flight = 0
        self.started = False

    async def start(self) -> None:
        self.started = True

    async def aclose(self) -> None:
        self.started = False

    def secrets(self) -> list[str]:
        return []

    async def send(self, request: ProviderRequest, *, timeout_s: float) -> ProviderResponse:
        self.requests.append(request)
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if self.latency_s:
                await asyncio.sleep(self.latency_s)
            out = self._responder(request)
            if asyncio.iscoroutine(out):
                out = await out
            if isinstance(out, BaseException):
                raise out
            text = out if isinstance(out, str) else json.dumps(out)
            image_bytes = sum(len(i.data) for i in request.images)
            usage = TokenUsage.from_provider({"usage": self.usage}) if self.usage else TokenUsage()
            return ProviderResponse(text=text, finish_reason="stop", usage=usage, latency_s=self.latency_s,
                                    status_code=200, request_bytes=image_bytes + len(request.static_prefix),
                                    image_bytes=image_bytes, model_reported=self.model,
                                    response_format_mode="json_object")
        finally:
            self.in_flight -= 1
