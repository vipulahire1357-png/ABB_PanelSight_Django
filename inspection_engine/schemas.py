"""Authoritative application-facing perception schema ``panelsight.perception.v1``.

This schema is distinct from the compact provider response schemas in
``inspection_engine.prompts``. Provider output is never returned directly: it is parsed,
validated, converted to canonical crop pixels and re-expressed in these models.
The engine performs perception only. There is no PASS/FAIL field anywhere in this schema.
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .coordinates import CANONICAL_CONVENTION, box_to_source
from .metrics import ProcessingMetrics

SCHEMA_VERSION = "panelsight.perception.v1"
ENGINE_VERSION = "3.0.0"


class ProcessingStatus(str, Enum):
    COMPLETE = "complete"            # successful extraction, no open uncertainty
    PARTIAL = "partial"              # usable extraction with explicit incomplete elements
    REVIEW_REQUIRED = "review_required"  # contradictions or ambiguity need a human
    ERROR = "error"                  # no trustworthy perception result


class ObservationStatus(str, Enum):
    OK = "ok"
    UNREADABLE = "unreadable"
    AMBIGUOUS = "ambiguous"
    OCCLUDED = "occluded"
    PARTIALLY_VISIBLE = "partially_visible"
    INVALID_GEOMETRY = "invalid_geometry"
    NOT_FOUND = "not_found"


class Visibility(str, Enum):
    VISIBLE = "visible"
    PARTIALLY_VISIBLE = "partially_visible"
    NOT_VISIBLE = "not_visible"
    UNKNOWN = "unknown"


class RowState(str, Enum):
    PRESENT = "present"
    EMPTY = "empty"                  # as reported by perception, not a confirmed physical absence
    PARTIALLY_VISIBLE = "partially_visible"
    NOT_VISIBLE = "not_visible"
    UNKNOWN = "unknown"


class Row(str, Enum):
    UPPER = "upper"
    LOWER = "lower"
    UNASSIGNED = "unassigned"


class Severity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    REVIEW = "review"
    ERROR = "error"


class PresenceState(str, Enum):
    VISIBLY_PRESENT = "visibly_present"
    VISIBLY_ABSENT = "visibly_absent"
    UNCERTAIN = "uncertain"
    NOT_ASSESSABLE = "not_assessable"


class Agreement(str, Enum):
    AGREES = "agrees"
    DISAGREES = "disagrees"
    NEW_READING = "new_reading"          # primary unreadable, verification read a value
    BOTH_UNREADABLE = "both_unreadable"
    VERIFICATION_UNREADABLE = "verification_unreadable"
    NOT_COMPARABLE = "not_comparable"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", use_enum_values=False)


BBox = tuple[int, int, int, int]


def _check_box(v: Any) -> Any:
    if v is None:
        return v
    x0, y0, x1, y1 = v
    if min(v) < 0 or x0 >= x1 or y0 >= y1:
        raise ValueError("bbox must be non-negative with xmin<xmax and ymin<ymax")
    return v


class Issue(_Model):
    code: str
    severity: Severity
    message: str
    observation_id: str | None = None
    field: str | None = None
    resolved_by: str | None = None  # verification_id that resolved this uncertainty, if any


class TextObservation(_Model):
    """Device ID label observation (OCR)."""
    observation_id: str = "d-id"
    text: str | None = None
    bbox: BBox | None = None
    status: ObservationStatus
    visibility: Visibility = Visibility.UNKNOWN
    flags: list[str] = Field(default_factory=list)
    verified: bool = False
    verification_ids: list[str] = Field(default_factory=list)

    @field_validator("bbox")
    @classmethod
    def _valid_box(cls, v: Any) -> Any:
        return _check_box(v)


class DeviceObservation(_Model):
    observation_id: str = "d001"
    bbox: BBox | None = None
    visibility: Visibility = Visibility.UNKNOWN
    status: ObservationStatus
    device_id: TextObservation | None = None
    flags: list[str] = Field(default_factory=list)
    reported_device_count: int | None = None

    @field_validator("bbox")
    @classmethod
    def _valid_box(cls, v: Any) -> Any:
        return _check_box(v)


class FerruleObservation(_Model):
    observation_id: str
    text: str | None = None
    bbox: BBox | None = None
    row: Row
    row_source: Literal["provider", "geometry", "conflict"] = "provider"
    position: int | None = Field(None, ge=1)
    status: ObservationStatus
    visibility: Visibility = Visibility.UNKNOWN
    flags: list[str] = Field(default_factory=list)
    verified: bool = False
    verification_ids: list[str] = Field(default_factory=list)

    @field_validator("bbox")
    @classmethod
    def _valid_box(cls, v: Any) -> Any:
        return _check_box(v)


class FerruleGroups(_Model):
    upper: list[FerruleObservation] = Field(default_factory=list)
    lower: list[FerruleObservation] = Field(default_factory=list)
    unassigned: list[FerruleObservation] = Field(default_factory=list)

    def all(self) -> list[FerruleObservation]:
        return [*self.upper, *self.lower, *self.unassigned]


class RowStates(_Model):
    upper: RowState = RowState.UNKNOWN
    lower: RowState = RowState.UNKNOWN
    source: Literal["provider", "unavailable"] = "unavailable"
    note: str = "Row states describe perception only. EMPTY is not confirmed physical absence."


class VerificationRecord(_Model):
    verification_id: str
    kind: Literal["ocr", "presence"]
    target_observation_id: str | None
    reason: str
    marker: int | None = None
    set_of_mark: bool = False
    roi_bbox: BBox | None = None
    original_text: str | None = None
    original_status: ObservationStatus | None = None
    observed_text: str | None = None
    observed_status: ObservationStatus | None = None
    legibility: Literal["legible", "partially_legible", "illegible"] | None = None
    presence: PresenceState | None = None
    agreement: Agreement | None = None
    from_cache: bool = False
    prompt_version: str
    error: "ErrorInfo | None" = None


class ImageInfo(_Model):
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    crop_offset_x: int = Field(ge=0)
    crop_offset_y: int = Field(ge=0)
    normalized_width: int = Field(gt=0)
    normalized_height: int = Field(gt=0)


class CoordinateInfo(_Model):
    frame: str = CANONICAL_CONVENTION["frame"]
    origin: str = CANONICAL_CONVENTION["origin"]
    x_axis: str = CANONICAL_CONVENTION["x_axis"]
    y_axis: str = CANONICAL_CONVENTION["y_axis"]
    box_format: str = CANONICAL_CONVENTION["box_format"]
    units: str = CANONICAL_CONVENTION["units"]
    right_bottom_exclusive: bool = True
    source_mapping: str = "source_box = [xmin+crop_offset_x, ymin+crop_offset_y, xmax+crop_offset_x, ymax+crop_offset_y]"
    provider_transform: dict[str, Any] | None = None


class Provenance(_Model):
    engine_version: str = ENGINE_VERSION
    provider: str
    model: str | None = None
    model_reported: str | None = None
    endpoint_host: str | None = None
    prompt_version: str
    prompt_sha256: str
    provider_schema_version: str
    response_format_mode: str | None = None
    outbound_profile: dict[str, Any] | None = None
    purpose: str
    cache_hit: bool = False


class ErrorInfo(_Model):
    code: str
    message: str
    retryable: bool = False
    ambiguous_outcome: bool = False


VerificationRecord.model_rebuild()


class PerceptionResult(_Model):
    schema_version: Literal["panelsight.perception.v1"] = SCHEMA_VERSION
    request_id: str
    acquisition_id: str
    source_sha256: str
    normalized_sha256: str
    cropped_image_id: str
    cropped_sha256: str
    image: ImageInfo
    coordinates: CoordinateInfo = Field(default_factory=CoordinateInfo)
    status: ProcessingStatus
    device: DeviceObservation | None = None
    ferrules: FerruleGroups = Field(default_factory=FerruleGroups)
    rows: RowStates = Field(default_factory=RowStates)
    issues: list[Issue] = Field(default_factory=list)
    verifications: list[VerificationRecord] = Field(default_factory=list)
    provenance: Provenance
    metrics: ProcessingMetrics = Field(default_factory=ProcessingMetrics)
    error: ErrorInfo | None = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @model_validator(mode="after")
    def _consistency(self) -> "PerceptionResult":
        if self.status == ProcessingStatus.ERROR and self.error is None:
            raise ValueError("error status requires error information")
        if self.status != ProcessingStatus.ERROR and self.error is not None:
            raise ValueError("error information requires error status")
        ids = [f.observation_id for f in self.ferrules.all()]
        if len(ids) != len(set(ids)):
            raise ValueError("observation identifiers must be unique")
        for name in ("upper", "lower", "unassigned"):
            for f in getattr(self.ferrules, name):
                if f.row.value != name:
                    raise ValueError("ferrule row does not match its group")
                if f.bbox is not None:
                    _within(f.bbox, self.image)
        if self.device and self.device.bbox:
            _within(self.device.bbox, self.image)
        if self.device and self.device.device_id and self.device.device_id.bbox:
            _within(self.device.device_id.bbox, self.image)
        return self

    def observation(self, observation_id: str) -> FerruleObservation | TextObservation | None:
        if self.device and self.device.device_id and self.device.device_id.observation_id == observation_id:
            return self.device.device_id
        for f in self.ferrules.all():
            if f.observation_id == observation_id:
                return f
        return None

    def to_source_box(self, bbox: BBox) -> BBox:
        """Map a crop-frame box to the Phase 2 normalized source frame."""
        return box_to_source(bbox, self.image.crop_offset_x, self.image.crop_offset_y)


def _within(box: BBox, image: ImageInfo) -> None:
    if box[2] > image.width or box[3] > image.height:
        raise ValueError("bbox exceeds image dimensions")


def perception_json_schema() -> dict[str, Any]:
    return PerceptionResult.model_json_schema()
