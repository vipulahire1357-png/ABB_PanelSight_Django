"""Provider response schemas (compact, provider-facing).

These are NOT the application schema. They describe exactly what the model is asked to
return. Every provider response is validated against these strict models
(``extra="forbid"``, strict types) before deterministic conversion into
``inspection_engine.schemas.PerceptionResult``.
Boxes here are in the provider convention (default ``[ymin, xmin, ymax, xmax]`` 0-1000
relative to the image as sent).
"""
from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

PRIMARY_SCHEMA_VERSION = "provider.primary.v1"
TARGETED_OCR_SCHEMA_VERSION = "provider.targeted_ocr.v1"
PRESENCE_SCHEMA_VERSION = "provider.presence.v1"

ProviderStatus = Literal["ok", "unreadable", "ambiguous", "occluded", "partially_visible"]
ProviderRowState = Literal["present", "empty", "partially_visible", "not_visible", "unknown"]
ProviderBox = Annotated[list[float], Field(max_length=16)]
ProviderText = Annotated[str, Field(max_length=512)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ProviderDevice(_Strict):
    box: ProviderBox | None
    visibility: Literal["visible", "partially_visible", "not_visible"]
    id_text: ProviderText | None
    id_box: ProviderBox | None
    id_status: Literal["ok", "unreadable", "ambiguous", "occluded", "not_found"]


class ProviderFerrule(_Strict):
    text: ProviderText | None
    box: ProviderBox | None
    row: Literal["upper", "lower", "unassigned"]
    status: ProviderStatus


class ProviderRows(_Strict):
    upper: ProviderRowState
    lower: ProviderRowState


class ProviderPrimary(_Strict):
    device: ProviderDevice | None
    ferrules: list[ProviderFerrule] = Field(max_length=1024)
    rows: ProviderRows
    device_count: int = Field(ge=0, le=100)
    issues: list[Annotated[str, Field(max_length=128)]] = Field(max_length=50)


class ProviderTargetedOCR(_Strict):
    marker: int = Field(ge=1, le=999)
    text: ProviderText | None
    legibility: Literal["legible", "partially_legible", "illegible"]
    status: Literal["ok", "unreadable", "ambiguous", "occluded", "partially_visible"]


class ProviderPresence(_Strict):
    marker: int = Field(ge=1, le=999)
    presence: Literal["visibly_present", "visibly_absent", "uncertain", "not_assessable"]
    region_visibility: Literal["sufficient", "insufficient"]


_BOX = {"anyOf": [{"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
                  {"type": "null"}]}
_TEXT = {"anyOf": [{"type": "string"}, {"type": "null"}]}
_STATUS = {"type": "string", "enum": ["ok", "unreadable", "ambiguous", "occluded", "partially_visible"]}
_ROW_STATE = {"type": "string", "enum": ["present", "empty", "partially_visible", "not_visible", "unknown"]}


def primary_json_schema() -> dict[str, Any]:
    ferrule = {"type": "object", "additionalProperties": False,
               "required": ["text", "box", "row", "status"],
               "properties": {"text": _TEXT, "box": _BOX,
                              "row": {"type": "string", "enum": ["upper", "lower", "unassigned"]},
                              "status": _STATUS}}
    device = {"type": "object", "additionalProperties": False,
              "required": ["box", "visibility", "id_text", "id_box", "id_status"],
              "properties": {"box": _BOX,
                             "visibility": {"type": "string", "enum": ["visible", "partially_visible", "not_visible"]},
                             "id_text": _TEXT, "id_box": _BOX,
                             "id_status": {"type": "string",
                                           "enum": ["ok", "unreadable", "ambiguous", "occluded", "not_found"]}}}
    return {"type": "object", "additionalProperties": False,
            "required": ["device", "ferrules", "rows", "device_count", "issues"],
            "properties": {
                "device": {"anyOf": [device, {"type": "null"}]},
                "ferrules": {"type": "array", "items": ferrule},
                "rows": {"type": "object", "additionalProperties": False, "required": ["upper", "lower"],
                         "properties": {"upper": _ROW_STATE, "lower": _ROW_STATE}},
                "device_count": {"type": "integer", "minimum": 0},
                "issues": {"type": "array", "items": {"type": "string"}},
            }}


def targeted_ocr_json_schema() -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False,
            "required": ["marker", "text", "legibility", "status"],
            "properties": {"marker": {"type": "integer"}, "text": _TEXT,
                           "legibility": {"type": "string", "enum": ["legible", "partially_legible", "illegible"]},
                           "status": _STATUS}}


def presence_json_schema() -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False,
            "required": ["marker", "presence", "region_visibility"],
            "properties": {"marker": {"type": "integer"},
                           "presence": {"type": "string", "enum": ["visibly_present", "visibly_absent",
                                                                     "uncertain", "not_assessable"]},
                           "region_visibility": {"type": "string", "enum": ["sufficient", "insufficient"]}}}
