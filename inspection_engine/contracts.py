"""Engine input contract and the Phase 2 ``AcquisitionOutput`` adapter.

The engine does not import Django. The host application obtains the typed Phase 2
contract with ``prepared_output(user, acquisition_id)`` and the verified crop path with
``image_file(user, acquisition_id, "crop")``, reads the exact PNG bytes and calls
:func:`engine_input_from_acquisition`. :func:`validate_engine_input` then re-verifies
schema version, status, hash, dimensions and safety limits before any paid request.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import uuid
from typing import Any, Literal, Mapping

import numpy as np
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .config import ImageLimits, OutboundProfile
from .exceptions import InputValidationError

SUPPORTED_ACQUISITION_SCHEMAS = frozenset({"1.0"})
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
MAX_CONTEXT_BYTES = 16_384


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, allow_inf_nan=False)


class Dimensions(_Frozen):
    width: int = Field(gt=0)
    height: int = Field(gt=0)


class CropRect(_Frozen):
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)


class Orientation(_Frozen):
    exif: int = Field(ge=1, le=8)
    original_to_normalized: tuple[tuple[int, int, int], tuple[int, int, int]]


class SourceMetadata(_Frozen):
    source_image_id: str
    source_sha256: str
    normalized_image_id: str
    normalized_sha256: str
    original_dimensions: Dimensions
    normalized_dimensions: Dimensions
    orientation: Orientation
    source_format: str

    @field_validator("source_sha256", "normalized_sha256")
    @classmethod
    def _hex(cls, v: str) -> str:
        if not _HEX64.match(v):
            raise ValueError("must be lowercase hexadecimal SHA-256")
        return v


class QualityMetrics(_Frozen):
    laplacian_variance: float
    mean_luminance: float
    dark_fraction: float
    bright_fraction: float
    sample_dimensions: Dimensions


class AcquisitionMetadata(_Frozen):
    """Pydantic mirror of Phase 2 ``AcquisitionOutput`` schema version 1.0."""
    acquisition_id: str
    schema_version: str
    method: str
    source: SourceMetadata
    crop: CropRect
    crop_dimensions: Dimensions
    cropped_image_id: str
    cropped_sha256: str
    quality: QualityMetrics
    quality_warnings: tuple[str, ...]
    status: str
    created_at: str

    @field_validator("cropped_sha256")
    @classmethod
    def _hex(cls, v: str) -> str:
        if not _HEX64.match(v):
            raise ValueError("must be lowercase hexadecimal SHA-256")
        return v


class InferenceOptions(BaseModel):
    """Explicit per-request options. ``purpose`` is recorded only; the pipeline is identical."""
    model_config = ConfigDict(frozen=True, extra="forbid")

    purpose: Literal["golden_reference", "inspection", "evaluation"] = "inspection"
    use_cache: bool = True
    cache_bypass: bool = False  # skip cache reads for controlled reanalysis (fresh result is stored)
    targeted_verification: bool | None = None  # None = engine configuration default
    verification_max_requests: int | None = Field(None, ge=0, le=64)
    outbound: OutboundProfile | None = None
    deadline_s: float | None = Field(None, gt=0, le=3600)
    max_requests: int | None = Field(None, ge=1, le=128)


class EngineInput(BaseModel):
    """Typed, Django-free engine input."""
    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    request_id: str = Field(default_factory=lambda: str(uuid.uuid4()), min_length=1, max_length=128)
    acquisition: AcquisitionMetadata
    image_bytes: bytes = Field(repr=False)
    # Authorization scope for cache isolation, e.g. "user:42" or "project:7:inspection".
    # None disables application-level caching for this request.
    authorization_scope: str | None = Field(None, max_length=256)
    options: InferenceOptions = InferenceOptions()
    # Opaque JSON-serialisable application context. Never sent to the provider.
    context: dict[str, Any] = Field(default_factory=dict)

    @field_validator("context")
    @classmethod
    def _context(cls, v: dict[str, Any]) -> dict[str, Any]:
        try:
            size = len(json.dumps(v, allow_nan=False))
        except (TypeError, ValueError):
            raise ValueError("context must be JSON-serialisable") from None
        if size > MAX_CONTEXT_BYTES:
            raise ValueError("context is too large")
        return v


def _as_mapping(output: Any) -> Mapping[str, Any]:
    if isinstance(output, Mapping):
        return output
    if hasattr(output, "as_dict"):
        return output.as_dict()
    raise InputValidationError("Unsupported acquisition object.", code="acquisition_unsupported")


def _jsonable(value: Any) -> Any:
    # dataclasses.asdict keeps tuples; JSON round trip yields lists which the strict model coerces poorly
    if isinstance(value, Mapping):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, tuple):
        return tuple(_jsonable(v) for v in value)
    return value


def acquisition_from_output(output: Any) -> AcquisitionMetadata:
    """Convert Phase 2 ``AcquisitionOutput`` (dataclass or its ``as_dict()``) to the typed mirror."""
    data = _as_mapping(output)
    version = data.get("schema_version")
    if version not in SUPPORTED_ACQUISITION_SCHEMAS:
        raise InputValidationError(f"Unsupported acquisition schema version: {version!r}.",
                                   code="acquisition_schema_unsupported")
    raw = _jsonable(dict(data))
    # orientation matrix and warnings may arrive as JSON lists
    try:
        src = dict(raw["source"])
        ori = dict(src["orientation"])
        ori["original_to_normalized"] = tuple(tuple(r) for r in ori["original_to_normalized"])
        src["orientation"] = ori
        raw["source"] = src
        raw["quality_warnings"] = tuple(raw.get("quality_warnings", ()))
        return AcquisitionMetadata.model_validate(raw)
    except (KeyError, TypeError, ValidationError) as exc:
        raise InputValidationError(f"Acquisition metadata is invalid: {exc}",
                                   code="acquisition_invalid") from None


def engine_input_from_acquisition(output: Any, png_bytes: bytes, *, authorization_scope: str | None,
                                  request_id: str | None = None, options: InferenceOptions | None = None,
                                  context: dict[str, Any] | None = None) -> EngineInput:
    """Adapter used by the host application. Performs metadata validation only;
    image integrity is verified by :func:`validate_engine_input` inside the engine."""
    if not isinstance(png_bytes, (bytes, bytearray, memoryview)):
        raise InputValidationError("Image must be bytes.", code="image_not_bytes")
    kwargs: dict[str, Any] = {
        "acquisition": acquisition_from_output(output),
        "image_bytes": bytes(png_bytes),
        "authorization_scope": authorization_scope,
        "options": options or InferenceOptions(),
        "context": context or {},
    }
    if request_id:
        kwargs["request_id"] = request_id
    try:
        return EngineInput(**kwargs)
    except ValidationError as exc:
        raise InputValidationError(f"Engine input is invalid: {exc.errors()[0]['msg']}",
                                   code="input_invalid") from None


class ValidatedImage:
    """Decoded, verified, read-only RGB crop (H x W x 3, uint8)."""

    __slots__ = ("rgb", "width", "height", "sha256")

    def __init__(self, rgb: np.ndarray, sha256: str):
        rgb.setflags(write=False)
        self.rgb = rgb
        self.height, self.width = rgb.shape[:2]
        self.sha256 = sha256


def validate_engine_input(item: EngineInput, limits: ImageLimits) -> ValidatedImage:
    """Integrity and safety checks. Raises ``InputValidationError`` before any provider call."""
    acq = item.acquisition
    if acq.schema_version not in SUPPORTED_ACQUISITION_SCHEMAS:
        raise InputValidationError("Unsupported acquisition schema version.", code="acquisition_schema_unsupported")
    if acq.status != "prepared":
        raise InputValidationError("Acquisition is not prepared.", code="acquisition_not_prepared")
    if (acq.crop.width, acq.crop.height) != (acq.crop_dimensions.width, acq.crop_dimensions.height):
        raise InputValidationError("Crop rectangle and crop dimensions disagree.", code="crop_dimensions_mismatch")
    nd = acq.source.normalized_dimensions
    if acq.crop.x + acq.crop.width > nd.width or acq.crop.y + acq.crop.height > nd.height:
        raise InputValidationError("Crop exceeds the normalized source frame.", code="crop_out_of_source")
    data = item.image_bytes
    if len(data) == 0:
        raise InputValidationError("Image is empty.", code="image_empty")
    if len(data) > limits.max_bytes:
        raise InputValidationError("Image exceeds the configured byte limit.", code="image_too_large")
    digest = hashlib.sha256(data).hexdigest()
    if digest != acq.cropped_sha256:
        raise InputValidationError("Image SHA-256 does not match the acquisition contract.",
                                   code="image_hash_mismatch")
    if not data.startswith(PNG_SIGNATURE):
        raise InputValidationError("Phase 2 crops must be PNG.", code="image_not_png")
    try:
        with Image.open(io.BytesIO(data)) as probe:
            if probe.format != "PNG" or getattr(probe, "n_frames", 1) != 1:
                raise InputValidationError("A single-frame PNG is required.", code="image_not_png")
            width, height = probe.size
            if width * height > limits.max_pixels or max(width, height) > limits.max_side:
                raise InputValidationError("Image exceeds the configured pixel limits.", code="image_too_large")
            if min(width, height) < limits.min_side:
                raise InputValidationError("Image is below the minimum side.", code="image_too_small")
            if (width, height) != (acq.crop_dimensions.width, acq.crop_dimensions.height):
                raise InputValidationError("Decoded image dimensions do not match the crop.",
                                           code="image_dimensions_mismatch")
            probe.load()
            rgb = np.asarray(probe.convert("RGB"), dtype=np.uint8).copy()
    except InputValidationError:
        raise
    except Exception:
        raise InputValidationError("Image could not be decoded.", code="image_undecodable") from None
    return ValidatedImage(rgb, digest)
