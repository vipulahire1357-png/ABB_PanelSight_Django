"""Strict provider-response validation and deterministic conversion to the application schema.

Nothing here invents coordinates or text. Contradictions and unreliable geometry are kept
and flagged; they are never silently repaired.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Type, TypeVar

from pydantic import BaseModel, ValidationError

from .config import GeometryConfig
from .coordinates import FrameTransform, ProviderBoxConvention, center, iou, provider_box_to_crop
from .exceptions import GeometryError, ResponseValidationError
from .provider_schemas import ProviderDevice, ProviderFerrule, ProviderPrimary
from .schemas import (
    DeviceObservation,
    FerruleGroups,
    FerruleObservation,
    Issue,
    ObservationStatus,
    ProcessingStatus,
    Row,
    RowState,
    RowStates,
    Severity,
    TextObservation,
    Visibility,
)

T = TypeVar("T", bound=BaseModel)
MAX_TEXT_LEN = 64
_FENCE = re.compile(r"^```(?:json)?\s*\n?(.*?)\n?\s*```$", re.DOTALL | re.IGNORECASE)
_PLACEHOLDERS = {"null", "none", "n/a", "na", "unknown", "unreadable", "illegible", "?", "??", "???"}
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

# code -> (severity, message)
ISSUES: dict[str, tuple[Severity, str]] = {
    "json_fenced": (Severity.INFO, "Provider wrapped JSON in a code fence; fence removed."),
    "device_not_detected": (Severity.REVIEW, "No device was detected in the crop."),
    "device_partially_visible": (Severity.WARNING, "Device is only partially visible."),
    "device_box_invalid": (Severity.REVIEW, "Device bounding box was invalid and was not used."),
    "device_visibility_conflict": (Severity.REVIEW, "Device visibility and reported geometry conflict."),
    "device_id_not_found": (Severity.WARNING, "No device ID label was observed."),
    "device_id_box_missing": (Severity.WARNING, "Device ID text was reported without a bounding box."),
    "device_id_box_invalid": (Severity.REVIEW, "Device ID bounding box was invalid and was not used."),
    "device_id_outside_device": (Severity.WARNING, "Device ID box does not intersect the device box."),
    "multiple_devices": (Severity.REVIEW, "More than one device is visible; target may be ambiguous."),
    "ferrule_box_invalid": (Severity.REVIEW, "Ferrule bounding box was invalid and was not used."),
    "box_clipped_within_tolerance": (Severity.INFO, "Box slightly exceeded the image and was clipped to it."),
    "box_implausibly_small": (Severity.WARNING, "Bounding box is implausibly small."),
    "status_text_contradiction": (Severity.REVIEW, "Reported status contradicts the reported text."),
    "text_unreadable": (Severity.WARNING, "Text is unreadable."),
    "text_ambiguous": (Severity.REVIEW, "Text characters are ambiguous."),
    "text_occluded": (Severity.WARNING, "Object is occluded."),
    "text_partially_visible": (Severity.WARNING, "Object is partially visible."),
    "text_placeholder": (Severity.WARNING, "Provider returned a placeholder instead of text; treated as null."),
    "text_whitespace_trimmed": (Severity.INFO, "Leading/trailing whitespace removed from text."),
    "text_non_ascii": (Severity.WARNING, "Text contains non-ASCII characters (e.g. typographic dashes); preserved."),
    "text_control_characters": (Severity.REVIEW, "Text contains control characters."),
    "text_too_long": (Severity.REVIEW, "Text is unusually long for an identifier."),
    "row_conflict": (Severity.REVIEW, "Provider row contradicts the ferrule position relative to the device."),
    "row_assigned_by_geometry": (Severity.INFO, "Unassigned ferrule placed in a row by deterministic geometry."),
    "row_unassigned": (Severity.WARNING, "Ferrule could not be assigned to a row."),
    "suspected_duplicate": (Severity.REVIEW, "Heavily overlapping ferrule detections (possible duplicate)."),
    "duplicate_text_in_row": (Severity.WARNING, "Identical identifier text appears more than once in a row."),
    "ferrule_overlaps_device_id": (Severity.REVIEW, "Ferrule box overlaps the device ID label."),
    "row_state_conflict": (Severity.REVIEW, "Reported row state contradicts the ferrule detections."),
    "row_reported_empty": (Severity.INFO, "Row reported empty by perception. This is not confirmed absence."),
    "row_partially_visible": (Severity.WARNING, "Row is only partially visible."),
    "row_not_visible": (Severity.WARNING, "Row is not visible."),
    "row_unknown": (Severity.WARNING, "Row state is unknown."),
    "no_ferrules_detected": (Severity.WARNING, "No ferrules were detected. Non-detection is not proof of absence."),
    "model_reported_issue": (Severity.WARNING, "The model reported an observation issue."),
    "verification_confirmed": (Severity.INFO, "Targeted verification exactly confirmed the primary reading."),
    "verification_disagreement": (Severity.REVIEW, "Targeted verification disagrees with the primary reading."),
    "verification_new_reading": (Severity.REVIEW, "Verification read text where primary perception could not."),
    "verification_unreadable": (Severity.WARNING, "Targeted verification could not read the text."),
    "verification_failed": (Severity.WARNING, "Targeted verification request failed."),
    "verification_budget_exhausted": (Severity.INFO, "Verification budget exhausted; remaining targets skipped."),
    "verification_not_possible": (Severity.WARNING, "Observation has no valid box; cannot be verified."),
}


def make_issue(code: str, observation_id: str | None = None, field: str | None = None,
               detail: str | None = None) -> Issue:
    severity, message = ISSUES.get(code, (Severity.WARNING, code.replace("_", " ")))
    if detail:
        message = f"{message} ({detail})"
    return Issue(code=code, severity=severity, message=message, observation_id=observation_id, field=field)


# --------------------------------------------------------------------------- JSON
def parse_strict_json(text: str, *, max_chars: int = 1_000_000) -> tuple[dict[str, Any], list[str]]:
    """Parse one JSON object. Rejects duplicate keys, NaN/Infinity, trailing prose, arrays."""
    if text is None or not str(text).strip():
        raise ResponseValidationError("Provider response is empty.", code="response_empty")
    raw = str(text).strip()
    if len(raw) > max_chars:
        raise ResponseValidationError("Provider response is too large.", code="response_too_large")
    flags: list[str] = []
    fenced = _FENCE.match(raw)
    if fenced:
        raw = fenced.group(1).strip()
        flags.append("json_fenced")

    def pairs(items):
        out: dict[str, Any] = {}
        for k, v in items:
            if k in out:
                raise ResponseValidationError(f"Duplicate JSON key: {k!r}.", code="response_duplicate_key")
            out[k] = v
        return out

    def bad_constant(name):
        raise ResponseValidationError(f"Non-finite JSON value: {name}.", code="response_non_finite")

    def finite_float(value):
        parsed = float(value)
        if not math.isfinite(parsed):
            bad_constant("overflow")
        return parsed

    def bounded_int(value):
        if len(value.lstrip("-")) > 20:
            raise ResponseValidationError("JSON integer is too large.", code="response_invalid_json")
        return int(value)

    try:
        data = json.loads(raw, object_pairs_hook=pairs, parse_constant=bad_constant,
                          parse_float=finite_float, parse_int=bounded_int)
    except ResponseValidationError:
        raise
    except json.JSONDecodeError as exc:
        code = "response_truncated_json" if exc.pos >= len(raw) - 1 else "response_invalid_json"
        raise ResponseValidationError("Provider response is not valid JSON.", code=code) from None
    except RecursionError:
        raise ResponseValidationError("Provider JSON is too deeply nested.", code="response_invalid_json") from None
    if not isinstance(data, dict):
        raise ResponseValidationError("Provider JSON is not an object.", code="response_not_object")
    return data, flags


def validate_provider(model: Type[T], data: dict[str, Any]) -> T:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        first = exc.errors()[0]
        kind = first.get("type", "")
        loc = ".".join(str(p) for p in first.get("loc", ()))
        if kind == "missing":
            code = "response_missing_field"
        elif kind == "extra_forbidden":
            code = "response_unexpected_field"
        else:
            code = "response_wrong_type"
        raise ResponseValidationError(f"Provider response violates its schema at '{loc}': {first.get('msg')}",
                                      code=code, location=loc) from None


# --------------------------------------------------------------------------- text
def clean_text(value: str | None) -> tuple[str | None, list[str]]:
    """Preserve text exactly (case, punctuation, hyphens). Only outer whitespace is removed, with a flag."""
    if value is None:
        return None, []
    flags: list[str] = []
    text = value.strip()
    if text != value:
        flags.append("text_whitespace_trimmed")
    if not text:
        return None, flags
    if text.lower() in _PLACEHOLDERS:
        return None, flags + ["text_placeholder"]
    if _CONTROL.search(text):
        flags.append("text_control_characters")
    if len(text) > MAX_TEXT_LEN:
        flags.append("text_too_long")
    if not text.isascii():
        flags.append("text_non_ascii")
    return text, flags


_STATUS_MAP = {
    "ok": ObservationStatus.OK, "unreadable": ObservationStatus.UNREADABLE,
    "ambiguous": ObservationStatus.AMBIGUOUS, "occluded": ObservationStatus.OCCLUDED,
    "partially_visible": ObservationStatus.PARTIALLY_VISIBLE, "not_found": ObservationStatus.NOT_FOUND,
}
_STATUS_ISSUE = {
    ObservationStatus.UNREADABLE: "text_unreadable", ObservationStatus.AMBIGUOUS: "text_ambiguous",
    ObservationStatus.OCCLUDED: "text_occluded", ObservationStatus.PARTIALLY_VISIBLE: "text_partially_visible",
}


def reconcile_status(text: str | None, status: ObservationStatus, flags: list[str]) -> ObservationStatus:
    """Explicitly flag contradictions. Contradictory observations become AMBIGUOUS for human review."""
    if status == ObservationStatus.OK and text is None and "text_placeholder" not in flags:
        flags.append("status_text_contradiction")
        return ObservationStatus.AMBIGUOUS
    if status == ObservationStatus.OK and text is None:
        return ObservationStatus.UNREADABLE
    if status in (ObservationStatus.UNREADABLE, ObservationStatus.NOT_FOUND) and text is not None:
        flags.append("status_text_contradiction")
        return ObservationStatus.AMBIGUOUS
    if "text_control_characters" in flags or "text_too_long" in flags:
        return ObservationStatus.AMBIGUOUS
    return status


def _visibility(status: ObservationStatus) -> Visibility:
    if status in (ObservationStatus.PARTIALLY_VISIBLE, ObservationStatus.OCCLUDED):
        return Visibility.PARTIALLY_VISIBLE
    if status == ObservationStatus.INVALID_GEOMETRY:
        return Visibility.UNKNOWN
    return Visibility.VISIBLE


# --------------------------------------------------------------------------- conversion
@dataclass
class ConversionContext:
    convention: ProviderBoxConvention
    transform: FrameTransform
    crop_width: int
    crop_height: int
    geometry: GeometryConfig


@dataclass
class PerceptionParts:
    device: DeviceObservation | None
    ferrules: FerruleGroups
    rows: RowStates
    issues: list[Issue] = field(default_factory=list)


def _box(raw: Any, ctx: ConversionContext, flags: list[str]):
    try:
        box, bflags = provider_box_to_crop(raw, ctx.convention, ctx.transform, ctx.crop_width,
                                           ctx.crop_height, ctx.geometry.provider_tolerance)
    except GeometryError as exc:
        flags.append(exc.code)
        return None
    flags.extend(bflags)
    if min(box[2] - box[0], box[3] - box[1]) < ctx.geometry.min_box_side_px:
        flags.append("box_implausibly_small")
    return box


def _flag_issues(flags: list[str], observation_id: str, issues: list[Issue], field_name: str | None = None) -> None:
    for f in dict.fromkeys(flags):
        if f in ISSUES:
            issues.append(make_issue(f, observation_id, field_name))


def build_device(pd: ProviderDevice | None, device_count: int, ctx: ConversionContext,
                 issues: list[Issue]) -> DeviceObservation | None:
    if device_count > 1:
        issues.append(make_issue("multiple_devices", detail=f"device_count={device_count}"))
    if pd is None:
        issues.append(make_issue("device_not_detected"))
        return None
    if pd.visibility == "not_visible":
        issues.append(make_issue("device_not_detected"))
        if pd.box is not None or pd.id_text is not None or device_count:
            issues.append(make_issue("device_visibility_conflict"))
        return None
    if device_count == 0:
        issues.append(make_issue("device_visibility_conflict"))
    dflags: list[str] = []
    dbox = _box(pd.box, ctx, dflags) if pd.box is not None else None
    status = ObservationStatus.OK
    if pd.box is None or dbox is None:
        status = ObservationStatus.INVALID_GEOMETRY
        issues.append(make_issue("device_box_invalid", "d001", "bbox",
                                 detail=next((f for f in dflags if f.startswith("box_")), "box_missing")))
    visibility = Visibility(pd.visibility)
    if visibility == Visibility.PARTIALLY_VISIBLE:
        issues.append(make_issue("device_partially_visible", "d001"))
        if status == ObservationStatus.OK:
            status = ObservationStatus.PARTIALLY_VISIBLE
    _flag_issues([f for f in dflags if f in ("box_clipped_within_tolerance", "box_implausibly_small")],
                 "d001", issues, "bbox")

    tflags: list[str] = []
    text, cflags = clean_text(pd.id_text)
    tflags += cflags
    id_status = reconcile_status(text, _STATUS_MAP[pd.id_status], tflags)
    id_box = None
    if pd.id_box is not None:
        bflags: list[str] = []
        id_box = _box(pd.id_box, ctx, bflags)
        if id_box is None:
            issues.append(make_issue("device_id_box_invalid", "d-id", "bbox",
                                     detail=next((f for f in bflags if f.startswith("box_")), None)))
            tflags.append("device_id_box_invalid")
        tflags += [f for f in bflags if f in ("box_clipped_within_tolerance", "box_implausibly_small")]
    elif text is not None:
        tflags.append("device_id_box_missing")
    if id_status == ObservationStatus.NOT_FOUND and text is None:
        issues.append(make_issue("device_id_not_found", "d-id"))
    if id_box and dbox and not (id_box[0] < dbox[2] and dbox[0] < id_box[2] and id_box[1] < dbox[3] and dbox[1] < id_box[3]):
        tflags.append("device_id_outside_device")
    if id_status in _STATUS_ISSUE:
        tflags.append(_STATUS_ISSUE[id_status])
    _flag_issues([f for f in tflags if f != "device_id_box_invalid"], "d-id", issues)
    device_id = TextObservation(
        observation_id="d-id", text=text, bbox=id_box, status=id_status,
        visibility=Visibility.NOT_VISIBLE if id_status == ObservationStatus.NOT_FOUND else _visibility(id_status),
        flags=list(dict.fromkeys(tflags)))
    return DeviceObservation(observation_id="d001", bbox=dbox, visibility=visibility, status=status,
                             device_id=device_id, flags=list(dict.fromkeys(dflags)),
                             reported_device_count=device_count)


@dataclass
class _Draft:
    text: str | None
    bbox: tuple[int, int, int, int] | None
    row: Row
    row_source: str
    status: ObservationStatus
    flags: list[str]


def _geometric_row(box, dbox, strict: bool) -> Row | None:
    _, cy = center(box)
    dy0, dy1 = dbox[1], dbox[3]
    if strict:
        if cy < dy0:
            return Row.UPPER
        if cy > dy1:
            return Row.LOWER
        return None
    band = 0.25 * (dy1 - dy0)
    if cy < dy0 + band:
        return Row.UPPER
    if cy > dy1 - band:
        return Row.LOWER
    return None


def build_ferrules(items: list[ProviderFerrule], device: DeviceObservation | None, ctx: ConversionContext,
                   issues: list[Issue]) -> FerruleGroups:
    if len(items) > ctx.geometry.max_ferrules:
        raise ResponseValidationError("Provider reported more ferrules than the configured limit.",
                                      code="response_too_many_observations")
    dbox = device.bbox if device else None
    drafts: list[_Draft] = []
    for item in items:
        flags: list[str] = []
        text, cflags = clean_text(item.text)
        flags += cflags
        status = reconcile_status(text, _STATUS_MAP[item.status], flags)
        bbox = _box(item.box, ctx, flags) if item.box is not None else None
        if bbox is None:
            if item.box is None:
                flags.append("box_missing")
            flags.append("ferrule_box_invalid")
            status = ObservationStatus.INVALID_GEOMETRY if status == ObservationStatus.OK else status
        row, source = Row(item.row), "provider"
        if bbox is not None and dbox is not None:
            if row == Row.UNASSIGNED:
                geo = _geometric_row(bbox, dbox, strict=True)
                if geo is not None:
                    row, source = geo, "geometry"
                    flags.append("row_assigned_by_geometry")
            else:
                geo = _geometric_row(bbox, dbox, strict=False)
                if geo is not None and geo != row:
                    row, source = Row.UNASSIGNED, "conflict"
                    flags.append("row_conflict")
        if row == Row.UNASSIGNED and source != "conflict":
            flags.append("row_unassigned")
        if status in _STATUS_ISSUE:
            flags.append(_STATUS_ISSUE[status])
        drafts.append(_Draft(text, bbox, row, source, status, flags))

    # duplicates and overlap with the device ID label
    id_box = device.device_id.bbox if device and device.device_id else None
    for i, a in enumerate(drafts):
        if a.bbox is None:
            continue
        for b in drafts[i + 1:]:
            if b.bbox is not None and iou(a.bbox, b.bbox) >= ctx.geometry.duplicate_iou:
                a.flags.append("suspected_duplicate")
                b.flags.append("suspected_duplicate")
        if id_box is not None and iou(a.bbox, id_box) > 0.3:
            a.flags.append("ferrule_overlaps_device_id")

    groups: dict[Row, list[_Draft]] = {Row.UPPER: [], Row.LOWER: [], Row.UNASSIGNED: []}
    for d in drafts:
        groups[d.row].append(d)
    for row in (Row.UPPER, Row.LOWER):
        texts = [d.text for d in groups[row] if d.text is not None]
        for d in groups[row]:
            if d.text is not None and texts.count(d.text) > 1:
                d.flags.append("duplicate_text_in_row")

    def key(d: _Draft):
        if d.bbox is None:
            return (1, 0.0, 0.0)
        cx, cy = center(d.bbox)
        return (0, cx, cy)

    out = FerruleGroups()
    counter = 0
    for row in (Row.UPPER, Row.LOWER, Row.UNASSIGNED):
        ordered = sorted(groups[row], key=key)
        position = 0
        for d in ordered:
            counter += 1
            oid = f"f{counter:03d}"
            pos = None
            if row != Row.UNASSIGNED and d.bbox is not None:
                position += 1
                pos = position
            flags = list(dict.fromkeys(d.flags))
            obs = FerruleObservation(observation_id=oid, text=d.text, bbox=d.bbox, row=row,
                                     row_source=d.row_source, position=pos, status=d.status,
                                     visibility=_visibility(d.status), flags=flags)
            getattr(out, row.value).append(obs)
            _flag_issues(flags, oid, issues)
    return out


_ROW_ISSUE = {RowState.PARTIALLY_VISIBLE: "row_partially_visible", RowState.NOT_VISIBLE: "row_not_visible",
              RowState.UNKNOWN: "row_unknown", RowState.EMPTY: "row_reported_empty"}


def build_rows(primary: ProviderPrimary, ferrules: FerruleGroups, issues: list[Issue]) -> RowStates:
    states = RowStates(upper=RowState(primary.rows.upper), lower=RowState(primary.rows.lower), source="provider")
    for name in ("upper", "lower"):
        state: RowState = getattr(states, name)
        count = len(getattr(ferrules, name))
        if state in (RowState.EMPTY, RowState.NOT_VISIBLE) and count > 0:
            issues.append(make_issue("row_state_conflict", field=f"rows.{name}",
                                     detail=f"{state.value} with {count} ferrule(s)"))
        elif state == RowState.PRESENT and count == 0:
            issues.append(make_issue("row_state_conflict", field=f"rows.{name}", detail="present with 0 ferrules"))
        if state in _ROW_ISSUE:
            issues.append(make_issue(_ROW_ISSUE[state], field=f"rows.{name}"))
    return states


_ISSUE_CODE = re.compile(r"[^a-z0-9_]+")


def convert_primary(primary: ProviderPrimary, ctx: ConversionContext, parse_flags: list[str]) -> PerceptionParts:
    issues: list[Issue] = [make_issue(f) for f in parse_flags if f in ISSUES]
    device = build_device(primary.device, primary.device_count, ctx, issues)
    ferrules = build_ferrules(primary.ferrules, device, ctx, issues)
    rows = build_rows(primary, ferrules, issues)
    if not ferrules.all():
        issues.append(make_issue("no_ferrules_detected"))
    for raw in primary.issues[:20]:
        code = _ISSUE_CODE.sub("_", str(raw).lower()).strip("_")[:64] or "unspecified"
        issues.append(make_issue("model_reported_issue", detail=code))
    return PerceptionParts(device=device, ferrules=ferrules, rows=rows, issues=issues)


def compute_status(device: DeviceObservation | None, ferrules: FerruleGroups, issues: list[Issue]) -> ProcessingStatus:
    """Deterministic processing status. Never PASS/FAIL."""
    open_issues = [i for i in issues if i.resolved_by is None]
    if any(i.severity == Severity.ERROR for i in open_issues):
        return ProcessingStatus.ERROR
    if any(i.severity == Severity.REVIEW for i in open_issues):
        return ProcessingStatus.REVIEW_REQUIRED
    if any(i.severity == Severity.WARNING for i in open_issues):
        return ProcessingStatus.PARTIAL
    observations = [*ferrules.all()]
    if device and device.device_id:
        observations.append(device.device_id)
    if any(o.status != ObservationStatus.OK and not o.verified for o in observations):
        return ProcessingStatus.PARTIAL
    return ProcessingStatus.COMPLETE
