"""ABBY gateway provider (OpenAI-compatible chat completions over HTTPX).

Request contract taken from the previous PanelSight implementation (reference repository):
  POST {base_url}{chat_path}
  image part {"type": "file", "url": <raw base64>, "mime_type", "media_type", "filename"}
  JSON mode  "response_format": {"type": "json_object"}
Response contract: choices[0].message.content, finish_reason and usage.

These are reference-repository behaviours, not independently verified live capabilities.
No fallback to any other provider is ever attempted.
"""
from __future__ import annotations

import asyncio
import base64
import email.utils
import json
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

import httpx

from ..config import AbbyConfig
from ..coordinates import ProviderBoxConvention
from ..exceptions import (
    EngineClosedError,
    ProviderAuthError,
    ProviderCapabilityError,
    ProviderConnectError,
    ProviderError,
    ProviderNetworkError,
    ProviderRateLimitError,
    ProviderRefusalError,
    ProviderRequestError,
    ProviderResponseError,
    ProviderServerError,
    ProviderTimeoutError,
    ProviderTruncatedError,
)
from ..metrics import TokenUsage
from ..redaction import redact
from .base import ProviderCapabilities, ProviderImage, ProviderRequest, ProviderResponse

TRUNCATION_REASONS = {"length", "max_tokens", "max_output_tokens"}
REFUSAL_REASONS = {"content_filter", "safety", "refusal", "recitation", "blocklist", "prohibited_content"}
CAPABILITY_HINTS = ("response_format", "json_schema", "json_object", "reasoning_effort")
MAX_RETRY_AFTER = 600.0


def parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    value = value.strip()
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = email.utils.parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        seconds = (when - datetime.now(timezone.utc)).total_seconds()
    if seconds != seconds:  # NaN
        return None
    return max(0.0, min(MAX_RETRY_AFTER, seconds))


def _error_text(response: httpx.Response) -> str:
    try:
        data = response.json()
    except Exception:
        return " ".join(response.text.split())[:400]
    err = data.get("error") or data.get("detail") or data if isinstance(data, dict) else data
    if isinstance(err, dict):
        return " ".join(f"{err.get('message', '')} {err.get('type', '')} {err.get('code', '')}".split())[:400]
    return " ".join(str(err).split())[:400]


def extract_message(data: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
    """Return (text, finish_reason, refusal) from an OpenAI-compatible envelope."""
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return None, None, None
    first = choices[0]
    finish = first.get("finish_reason")
    message = first.get("message") if isinstance(first.get("message"), dict) else {}
    refusal = message.get("refusal") if isinstance(message.get("refusal"), str) else None
    content = message.get("content")
    if isinstance(content, list):
        parts = [p.get("text") for p in content
                 if isinstance(p, dict) and p.get("type", "text") == "text"]
        content = "".join(parts) if all(isinstance(p, str) for p in parts) else None
    if not isinstance(content, str):
        content = None
    return content, (str(finish) if finish is not None else None), refusal


class AbbyProvider:
    name = "abby"

    capabilities = ProviderCapabilities(
        json_object="verified_reference",
        json_schema="unverified",
        reasoning_effort="unverified",
        implicit_cache_metrics="unverified",
        explicit_context_cache="unavailable",
        image_input="verified_reference",
        usage_reporting="verified_reference",
    )

    def __init__(self, config: AbbyConfig, *, transport: httpx.AsyncBaseTransport | None = None):
        self._config = config
        self._key = config.require_api_key()  # raises ConfigError when absent (never at import)
        self._transport = transport
        self._http: httpx.AsyncClient | None = None
        self.model = config.model
        self.box_convention = ProviderBoxConvention(order=config.box_order, scale=config.box_scale)
        self.endpoint_host = urlsplit(config.base_url).hostname
        self.response_format_mode = config.response_format

    # -------------------------------------------------------------- lifecycle
    async def start(self) -> None:
        if self._http is None:
            c = self._config
            self._http = httpx.AsyncClient(
                timeout=httpx.Timeout(c.request_timeout_s, connect=c.connect_timeout_s),
                verify=c.tls_verify(),
                transport=self._transport,
                limits=httpx.Limits(max_connections=32, max_keepalive_connections=8),
                headers=self._headers(),
                follow_redirects=False,
                trust_env=False,
            )

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    def secrets(self) -> list[str]:
        return [self._key]

    def _headers(self) -> dict[str, str]:
        c = self._config
        value = f"{c.auth_scheme} {self._key}".strip() if c.auth_scheme.strip() else self._key
        return {c.auth_header: value, "Content-Type": "application/json",
                "Accept": "application/json", "Accept-Encoding": "identity"}

    # -------------------------------------------------------------- payload
    def image_part(self, image: ProviderImage) -> dict[str, Any]:
        encoded = base64.b64encode(image.data).decode("ascii")
        if self._config.image_part_style == "openai_image_url":
            return {"type": "image_url", "image_url": {"url": f"data:{image.mime_type};base64,{encoded}"}}
        return {"type": "file", "url": encoded, "mime_type": image.mime_type,
                "media_type": image.mime_type, "filename": image.filename}

    def build_payload(self, request: ProviderRequest) -> dict[str, Any]:
        c = self._config
        # Static instructions first (system + static prefix), dynamic text and images last.
        content: list[dict[str, Any]] = [{"type": "text", "text": request.static_prefix}]
        if request.dynamic_suffix:
            content.append({"type": "text", "text": request.dynamic_suffix})
        content.extend(self.image_part(img) for img in request.images)
        payload: dict[str, Any] = {
            "model": c.model,
            "max_tokens": request.max_output_tokens,
            "messages": [{"role": "system", "content": request.system},
                         {"role": "user", "content": content}],
        }
        if c.temperature is not None:
            payload["temperature"] = c.temperature
        if c.response_format == "json_object":
            payload["response_format"] = {"type": "json_object"}
        elif c.response_format == "json_schema" and request.json_schema is not None:
            payload["response_format"] = {"type": "json_schema", "json_schema": {
                "name": request.schema_name, "schema": request.json_schema, "strict": True}}
        if c.reasoning_effort:
            payload["reasoning_effort"] = c.reasoning_effort
        return payload

    # -------------------------------------------------------------- send
    async def send(self, request: ProviderRequest, *, timeout_s: float) -> ProviderResponse:
        if self._http is None:
            raise EngineClosedError("ABBY provider is not started.")
        payload = self.build_payload(request)
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
        image_bytes = sum(len(i.data) for i in request.images)
        started = time.perf_counter()
        request_timeout = min(timeout_s, self._config.request_timeout_s)
        timeout = httpx.Timeout(request_timeout, connect=min(self._config.connect_timeout_s, request_timeout))
        try:
            response = await asyncio.wait_for(
                self._read_response(body, timeout), timeout=request_timeout
            )
        except httpx.ConnectTimeout:
            raise ProviderConnectError("Connection to ABBY timed out before the request was sent.") from None
        except httpx.ConnectError as err:
            raise ProviderConnectError(f"Could not connect to ABBY: {type(err).__name__}") from None
        except (httpx.TimeoutException, asyncio.TimeoutError):
            raise ProviderTimeoutError("ABBY request timed out after sending; outcome unknown.") from None
        except httpx.TransportError as err:
            raise ProviderNetworkError(f"Network error during ABBY request: {type(err).__name__}") from None
        latency = time.perf_counter() - started
        self._raise_for_status(response)
        return self._parse(response, latency, len(body), image_bytes)

    async def _read_response(self, body: bytes, timeout: httpx.Timeout) -> httpx.Response:
        async with self._http.stream(  # type: ignore[union-attr]
            "POST", self._config.endpoint, content=body, timeout=timeout
        ) as stream:
            if stream.headers.get("content-encoding", "identity").lower() != "identity":
                raise ProviderResponseError("ABBY returned an unsupported content encoding.")
            chunks = bytearray()
            async for chunk in stream.aiter_bytes(chunk_size=min(65536, self._config.max_response_bytes + 1)):
                if len(chunks) + len(chunk) > self._config.max_response_bytes:
                    raise ProviderResponseError("ABBY response exceeds the configured size limit.")
                chunks.extend(chunk)
            return httpx.Response(stream.status_code, headers=stream.headers,
                                  content=bytes(chunks), request=stream.request)

    def _raise_for_status(self, response: httpx.Response) -> None:
        status = response.status_code
        if status == 200:
            return
        # Provider error bodies may echo images or credentials. Inspect only for
        # capability hints and never include their content in errors or logs.
        hint = _error_text(response).lower() if status in (400, 422) else ""
        retry_after = parse_retry_after(response.headers.get("Retry-After"))
        if status in (401, 403):
            raise ProviderAuthError(f"HTTP {status}: ABBY rejected the credentials.", status=status)
        if status == 429:
            raise ProviderRateLimitError("HTTP 429: ABBY rate limit.", status=status, retry_after=retry_after)
        if status in (408, 425):
            raise ProviderServerError(f"HTTP {status}: transient gateway condition.", status=status,
                                      retry_after=retry_after)
        if status >= 500:
            if status in (501, 505):
                raise ProviderRequestError(f"HTTP {status}: ABBY request rejected.", status=status)
            raise ProviderServerError(f"HTTP {status}: ABBY server error.", status=status,
                                      retry_after=retry_after)
        if status in (400, 422) and any(h in hint for h in CAPABILITY_HINTS):
            raise ProviderCapabilityError(
                f"HTTP {status}: ABBY rejected a configured request parameter. "
                "Review the configured response format and reasoning settings.", status=status)
        raise ProviderRequestError(f"HTTP {status}: ABBY request rejected.", status=status)

    def _parse(self, response: httpx.Response, latency: float, request_bytes: int, image_bytes: int) -> ProviderResponse:
        if len(response.content) > self._config.max_response_bytes:
            raise ProviderResponseError("ABBY response exceeds the configured size limit.", status=200)
        try:
            data = response.json()
        except ValueError:
            raise ProviderResponseError("ABBY returned HTTP 200 with a non-JSON body.", status=200) from None
        if not isinstance(data, dict):
            raise ProviderResponseError("ABBY returned an unexpected envelope.", status=200)
        if "error" in data and "choices" not in data:
            raise ProviderResponseError("ABBY returned an error envelope with HTTP 200.", status=200)
        text, finish, refusal = extract_message(data)
        usage = TokenUsage.from_provider(data)
        if refusal or (finish or "").lower() in REFUSAL_REASONS:
            raise ProviderRefusalError("ABBY/model refused or filtered the request.", status=200)
        if (finish or "").lower() in TRUNCATION_REASONS:
            raise ProviderTruncatedError("ABBY response was truncated (finish_reason=length).", status=200)
        if text is None or not text.strip():
            raise ProviderResponseError("ABBY returned an empty response.", status=200)
        if self._key in text:
            raise ProviderResponseError("ABBY returned credential-bearing content.", status=200)
        model = (redact(data["model"].replace(self._key, "[REDACTED]"), [self._key], max_len=128)
                 if isinstance(data.get("model"), str) else None)
        return ProviderResponse(text=text, finish_reason=finish, usage=usage, latency_s=latency,
                                status_code=200, request_bytes=request_bytes, image_bytes=image_bytes,
                                model_reported=model, response_format_mode=self._config.response_format)


def is_provider_error(exc: BaseException) -> bool:
    return isinstance(exc, ProviderError)
