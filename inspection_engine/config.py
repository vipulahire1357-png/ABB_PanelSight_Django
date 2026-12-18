"""Typed engine configuration and the explicit PANELSIGHT_ adapter.

The engine never reads environment variables or ``.env`` files by itself. The host
application owns configuration (``panelsight/settings``) and passes either a mapping of
``PANELSIGHT_*`` values or its Django settings object through the adapters below.
Importing this module, building defaults and running offline tests never require an API key.
"""
from __future__ import annotations

import re
import ssl
from pathlib import Path
from typing import Any, Literal, Mapping
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)

from .exceptions import ConfigError

PLACEHOLDER_KEYS = {"api_key_here", "paste_your_abby_api_key_here", "changeme", "your-key", "xxx"}


class AbbyConfig(BaseModel):
    """ABBY gateway settings. Defaults are reference-repository values, not verified capabilities."""
    model_config = ConfigDict(frozen=True, extra="forbid")

    base_url: str = "https://api.abby.abb.com"
    chat_path: str = "/api/v1/chat/completions"
    model: str = "gemini-3.8-flash"
    api_key: SecretStr | None = None
    auth_header: str = "Authorization"
    auth_scheme: str = "Bearer"
    verify_tls: bool = True
    ca_bundle: Path | None = None
    connect_timeout_s: float = Field(10.0, gt=0, le=120)
    request_timeout_s: float = Field(90.0, gt=0, le=900)
    # json_object: verified in the reference repository. json_schema: unverified, opt-in.
    # none: prompt-only JSON. No automatic fallback between modes.
    response_format: Literal["json_object", "json_schema", "none"] = "json_object"
    # abby_file: verified in the reference repository. openai_image_url: unverified, opt-in.
    image_part_style: Literal["abby_file", "openai_image_url"] = "abby_file"
    # Sent only when explicitly configured (unverified on the ABBY gateway).
    reasoning_effort: Literal["minimal", "low", "medium", "high"] | None = None
    temperature: float | None = Field(None, ge=0.0, le=2.0)
    confirmed_capabilities: frozenset[str] = frozenset()
    max_output_tokens: int = Field(4096, ge=64, le=65536)
    verify_max_output_tokens: int = Field(256, ge=32, le=8192)
    # Provider coordinate convention for returned boxes (isolated in the adapter).
    box_order: Literal["yxyx", "xyxy"] = "yxyx"
    box_scale: float = Field(1000.0, gt=0)
    max_response_bytes: int = Field(2_000_000, ge=1024)

    @field_validator("base_url")
    @classmethod
    def _https(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        parts = urlsplit(v)
        try:
            port = parts.port
        except ValueError:
            raise ValueError("Invalid ABBY port") from None
        if (parts.scheme != "https" or parts.hostname != "api.abby.abb.com"
                or port not in (None, 443) or parts.username is not None
                or parts.password is not None or parts.path or parts.query or parts.fragment):
            raise ValueError("ABBY base URL must be the approved HTTPS gateway")
        return v

    @field_validator("chat_path")
    @classmethod
    def _path(cls, v: str) -> str:
        v = v.strip()
        if not re.fullmatch(r"/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", v):
            raise ValueError("ABBY chat path must be an absolute path without query or traversal")
        return v

    @field_validator("auth_header")
    @classmethod
    def _header(cls, v: str) -> str:
        v = v.strip()
        if not re.fullmatch(r"[A-Za-z0-9-]+", v) or v.lower() in {
            "host", "content-type", "content-length", "accept", "connection",
        }:
            raise ValueError("invalid authentication header name")
        return v

    @field_validator("auth_scheme")
    @classmethod
    def _scheme(cls, v: str) -> str:
        if v and not re.fullmatch(r"[A-Za-z0-9_-]+", v):
            raise ValueError("invalid authentication scheme")
        return v

    @model_validator(mode="after")
    def _capabilities(self):
        allowed = {"json_schema", "reasoning_effort", "openai_image_url", "temperature"}
        if not self.confirmed_capabilities <= allowed:
            raise ValueError("unknown ABBY capability")
        required = set()
        if self.response_format == "json_schema":
            required.add("json_schema")
        if self.image_part_style == "openai_image_url":
            required.add("openai_image_url")
        if self.reasoning_effort is not None:
            required.add("reasoning_effort")
        if self.temperature is not None:
            required.add("temperature")
        if not required <= self.confirmed_capabilities:
            raise ValueError("optional ABBY parameters require confirmed capabilities")
        if not self.verify_tls:
            raise ValueError("TLS verification is required")
        return self

    @property
    def endpoint(self) -> str:
        return self.base_url + self.chat_path

    def has_api_key(self) -> bool:
        return bool(self.api_key and self.api_key.get_secret_value().strip())

    def require_api_key(self) -> str:
        if not self.has_api_key():
            raise ConfigError("PANELSIGHT_ABBY_API_KEY is not configured.", code="provider_not_configured")
        key = self.api_key.get_secret_value().strip()  # type: ignore[union-attr]
        if key.lower() in PLACEHOLDER_KEYS:
            raise ConfigError("PANELSIGHT_ABBY_API_KEY contains a placeholder value.",
                              code="provider_not_configured")
        return key

    def tls_verify(self) -> bool | ssl.SSLContext:
        if self.ca_bundle is not None:
            if not Path(self.ca_bundle).is_file():
                raise ConfigError("Configured CA bundle file was not found.")
            return ssl.create_default_context(cafile=str(self.ca_bundle))
        return self.verify_tls


class ImageLimits(BaseModel):
    """Engine-side safety limits. Defaults mirror the Phase 2 PANELSIGHT_IMAGE_* defaults."""
    model_config = ConfigDict(frozen=True, extra="forbid")

    max_bytes: int = Field(20 * 1024 * 1024, gt=0)
    max_pixels: int = Field(24_000_000, gt=0)
    max_side: int = Field(16000, gt=0)
    min_side: int = Field(32, gt=0)


class OutboundProfile(BaseModel):
    """Encoding of derivative images sent to the provider. Benchmarkable alternatives."""
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = "default"
    max_long_side: int | None = Field(2048, ge=128, le=16000)  # None = never downscale
    format: Literal["png", "jpeg", "webp"] = "png"
    jpeg_quality: int = Field(92, ge=50, le=100)
    png_compress_level: int = Field(3, ge=0, le=9)


class VerificationConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    # Paid targeted verification is disabled by default.
    enabled: bool = False
    max_requests_per_image: int = Field(6, ge=0, le=64)
    use_set_of_mark: bool = True
    roi_context_ratio: float = Field(0.75, ge=0.0, le=5.0)
    roi_min_context_px: int = Field(24, ge=0, le=2000)
    roi_min_short_side: int = Field(256, ge=32, le=4096)  # upscale small ROIs for OCR
    roi_max_long_side: int = Field(1024, ge=64, le=8192)
    presence_min_region_px: int = Field(12, ge=1)
    presence_blur_threshold: float = Field(15.0, ge=0)


class CacheConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = True
    ttl_seconds: int = Field(3600, ge=1, le=7 * 86400)
    max_entries: int = Field(512, ge=1, le=100_000)
    max_entry_bytes: int = Field(1_000_000, ge=1024)


class ConcurrencyConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    max_concurrent_requests: int = Field(3, ge=1, le=64)
    max_concurrent_images: int = Field(2, ge=1, le=64)
    max_retries: int = Field(2, ge=0, le=8)
    # Requests whose outcome is ambiguous (read timeout, 5xx, broken connection) are not
    # retried by default because the paid request may already have been processed.
    retry_ambiguous: bool = False
    backoff_base_s: float = Field(1.0, ge=0.0, le=30)
    backoff_max_s: float = Field(20.0, ge=0.0, le=120)
    max_retry_after_s: float = Field(60.0, ge=0.0, le=600)
    operation_deadline_s: float = Field(180.0, gt=0, le=3600)
    max_requests_per_image: int = Field(8, ge=1, le=128)  # primary + verification


class GeometryConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    # Provider boxes up to this many normalized units outside [0, scale] are clipped and
    # flagged explicitly. Anything beyond is rejected.
    provider_tolerance: float = Field(5.0, ge=0.0, le=50.0)
    duplicate_iou: float = Field(0.6, gt=0, le=1)
    min_box_side_px: int = Field(2, ge=1)
    max_ferrules: int = Field(128, ge=1, le=1024)


class EngineConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    provider: Literal["abby", "none"] = "abby"
    abby: AbbyConfig = AbbyConfig()
    limits: ImageLimits = ImageLimits()
    outbound: OutboundProfile = OutboundProfile()
    verification: VerificationConfig = VerificationConfig()
    cache: CacheConfig = CacheConfig()
    concurrency: ConcurrencyConfig = ConcurrencyConfig()
    geometry: GeometryConfig = GeometryConfig()

    def redacted(self) -> dict[str, Any]:
        data = self.model_dump(mode="json")
        data["abby"]["api_key"] = "set" if self.abby.has_api_key() else "not set"
        return data

    def secrets(self) -> list[str]:
        return [self.abby.api_key.get_secret_value()] if self.abby.has_api_key() else []  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# PANELSIGHT_ adapter. Names below extend the namespace already used by the host
# application's .env.example and settings/base.py. (section, field) -> variable suffix.
# ---------------------------------------------------------------------------
ENV_MAP: dict[tuple[str, str], str] = {
    ("", "provider"): "INFERENCE_PROVIDER",
    ("abby", "base_url"): "ABBY_BASE_URL",
    ("abby", "api_key"): "ABBY_API_KEY",
    ("abby", "model"): "ABBY_MODEL",
    ("abby", "chat_path"): "ABBY_CHAT_PATH",
    ("abby", "auth_header"): "ABBY_AUTH_HEADER",
    ("abby", "auth_scheme"): "ABBY_AUTH_SCHEME",
    ("abby", "verify_tls"): "ABBY_VERIFY_TLS",
    ("abby", "ca_bundle"): "ABBY_CA_BUNDLE",
    ("abby", "connect_timeout_s"): "ABBY_CONNECT_TIMEOUT_SECONDS",
    ("abby", "request_timeout_s"): "ABBY_REQUEST_TIMEOUT_SECONDS",
    ("abby", "response_format"): "ABBY_RESPONSE_FORMAT",
    ("abby", "image_part_style"): "ABBY_IMAGE_PART_STYLE",
    ("abby", "reasoning_effort"): "ABBY_REASONING_EFFORT",
    ("abby", "confirmed_capabilities"): "ABBY_CONFIRMED_CAPABILITIES",
    ("abby", "temperature"): "ABBY_TEMPERATURE",
    ("abby", "max_output_tokens"): "ABBY_MAX_OUTPUT_TOKENS",
    ("abby", "verify_max_output_tokens"): "ABBY_VERIFY_MAX_OUTPUT_TOKENS",
    ("abby", "box_order"): "ABBY_BOX_ORDER",
    ("abby", "box_scale"): "ABBY_BOX_SCALE",
    ("limits", "max_bytes"): "IMAGE_MAX_BYTES",
    ("limits", "max_pixels"): "IMAGE_MAX_PIXELS",
    ("limits", "max_side"): "IMAGE_MAX_SIDE",
    ("limits", "min_side"): "IMAGE_MIN_CROP_SIDE",
    ("outbound", "max_long_side"): "INFERENCE_OUTBOUND_MAX_SIDE",
    ("outbound", "format"): "INFERENCE_OUTBOUND_FORMAT",
    ("outbound", "jpeg_quality"): "INFERENCE_OUTBOUND_JPEG_QUALITY",
    ("verification", "enabled"): "TARGETED_VERIFICATION_ENABLED",
    ("verification", "max_requests_per_image"): "TARGETED_VERIFICATION_MAX_REQUESTS",
    ("verification", "use_set_of_mark"): "TARGETED_VERIFICATION_SET_OF_MARK",
    ("cache", "enabled"): "INFERENCE_CACHE_ENABLED",
    ("cache", "ttl_seconds"): "INFERENCE_CACHE_TTL_SECONDS",
    ("cache", "max_entries"): "INFERENCE_CACHE_MAX_ENTRIES",
    ("concurrency", "max_concurrent_requests"): "INFERENCE_MAX_CONCURRENCY",
    ("concurrency", "max_concurrent_images"): "INFERENCE_MAX_CONCURRENT_IMAGES",
    ("concurrency", "max_retries"): "INFERENCE_MAX_RETRIES",
    ("concurrency", "retry_ambiguous"): "INFERENCE_RETRY_AMBIGUOUS",
    ("concurrency", "operation_deadline_s"): "INFERENCE_DEADLINE_SECONDS",
    ("concurrency", "max_requests_per_image"): "INFERENCE_MAX_REQUESTS_PER_IMAGE",
}
PREFIX = "PANELSIGHT_"


def _coerce(section: str, field: str, raw: str) -> Any:
    raw = raw.strip()
    if section == "" and field == "provider":
        value = raw.lower()
        return "none" if value in {"", "none", "disabled"} else value
    if section == "outbound" and field == "max_long_side" and raw.lower() in {"none", "0", "original"}:
        return None
    if section == "abby" and field == "reasoning_effort" and raw.lower() in {"", "none"}:
        return None
    if section == "abby" and field == "auth_scheme" and raw.lower() == "none":
        return ""
    if section == "abby" and field == "confirmed_capabilities":
        return frozenset(part.strip() for part in raw.split(",") if part.strip())
    if field in {"enabled", "verify_tls", "use_set_of_mark", "retry_ambiguous"}:
        low = raw.lower()
        if low not in {"true", "false", "1", "0", "yes", "no"}:
            raise ConfigError(f"{PREFIX}{ENV_MAP[(section, field)]} must be a boolean.")
        return low in {"true", "1", "yes"}
    return raw


def config_from_panelsight(values: Mapping[str, Any], **overrides: Any) -> EngineConfig:
    """Build EngineConfig from PANELSIGHT_* values (e.g. ``os.environ`` or a dict).

    Empty values are treated as unset. ``overrides`` are section dicts, e.g.
    ``cache={"enabled": False}``. Unknown keys in ``values`` are ignored.
    """
    sections: dict[str, dict[str, Any]] = {}
    top: dict[str, Any] = {}
    for (section, field), suffix in ENV_MAP.items():
        raw = values.get(PREFIX + suffix)
        if raw is None or str(raw).strip() == "":
            continue
        value = _coerce(section, field, str(raw))
        if section:
            sections.setdefault(section, {})[field] = value
        else:
            top[field] = value
    for key, value in overrides.items():
        if isinstance(value, dict):
            sections.setdefault(key, {}).update(value)
        else:
            top[key] = value
    try:
        built = {name: data for name, data in sections.items()}
        return EngineConfig(**top, **built)
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())
        raise ConfigError(f"Invalid engine configuration: {problems}") from None


def config_from_django_settings(settings: Any, environ: Mapping[str, str] | None = None,
                                **overrides: Any) -> EngineConfig:
    """Adapter for the host Django settings module.

    Reads ``INFERENCE_PROVIDER``, ``ABBY_CONFIG`` and ``IMAGE_*`` from Django settings and
    optional engine tuning from ``settings.INSPECTION_ENGINE`` (a dict of PANELSIGHT_* keys)
    and, if given, ``environ``. Settings attributes take precedence over ``environ``.
    """
    values: dict[str, Any] = dict(environ or {})
    values.update(getattr(settings, "INSPECTION_ENGINE", {}) or {})
    provider = getattr(settings, "INFERENCE_PROVIDER", None)
    if provider is not None:
        values[PREFIX + "INFERENCE_PROVIDER"] = provider
    abby = getattr(settings, "ABBY_CONFIG", None) or {}
    for key, suffix in (("base_url", "ABBY_BASE_URL"), ("api_key", "ABBY_API_KEY"), ("model", "ABBY_MODEL")):
        if abby.get(key):
            values[PREFIX + suffix] = abby[key]
    for attr, suffix in (("IMAGE_MAX_BYTES", "IMAGE_MAX_BYTES"), ("IMAGE_MAX_PIXELS", "IMAGE_MAX_PIXELS"),
                         ("IMAGE_MAX_SIDE", "IMAGE_MAX_SIDE"), ("IMAGE_MIN_CROP_SIDE", "IMAGE_MIN_CROP_SIDE")):
        if getattr(settings, attr, None) is not None:
            values[PREFIX + suffix] = str(getattr(settings, attr))
    return config_from_panelsight(values, **overrides)
