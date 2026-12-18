"""Strict JSON parsing, provider schema validation and deterministic observation building."""
import json

import pytest

from inspection_engine.config import GeometryConfig
from inspection_engine.coordinates import FrameTransform, ProviderBoxConvention
from inspection_engine.exceptions import ResponseValidationError
from inspection_engine.provider_schemas import ProviderPrimary
from inspection_engine.schemas import ObservationStatus, ProcessingStatus, RowState
from inspection_engine.testing import make_device_image, primary_response
from inspection_engine.validation import (
    ConversionContext,
    clean_text,
    compute_status,
    convert_primary,
    parse_strict_json,
    validate_provider,
)


def ctx(w, h):
    return ConversionContext(ProviderBoxConvention(), FrameTransform.identity(w, h), w, h, GeometryConfig())


def convert(data, truth):
    parsed = validate_provider(ProviderPrimary, data)
    parts = convert_primary(parsed, ctx(truth.width, truth.height), [])
    return parts, compute_status(parts.device, parts.ferrules, parts.issues)


@pytest.fixture
def truth():
    return make_device_image()[1]


@pytest.mark.parametrize("text,code", [
    ("", "response_empty"), ("not json", "response_invalid_json"), ("[1,2]", "response_not_object"),
    ('{"a": 1, "a": 2}', "response_duplicate_key"), ('{"a": NaN}', "response_non_finite"),
    ('{"a": Infinity}', "response_non_finite"), ('{"a": 1', "response_truncated_json"),
    ('Here you go: {"a": 1}', "response_invalid_json"),
])
def test_strict_json_rejections(text, code):
    with pytest.raises(ResponseValidationError) as e:
        parse_strict_json(text)
    assert e.value.code == code


def test_nested_duplicate_key_rejected():
    with pytest.raises(ResponseValidationError) as e:
        parse_strict_json('{"device": {"box": [1,2,3,4], "box": [1,2,3,4]}}')
    assert e.value.code == "response_duplicate_key"


def test_fenced_json_flagged():
    data, flags = parse_strict_json('```json\n{"a": 1}\n```')
    assert data == {"a": 1} and flags == ["json_fenced"]


def test_schema_violations(truth):
    good = primary_response(truth)
    missing = {k: v for k, v in good.items() if k != "rows"}
    with pytest.raises(ResponseValidationError) as e:
        validate_provider(ProviderPrimary, missing)
    assert e.value.code == "response_missing_field"
    extra = dict(good, verdict="PASS")
    with pytest.raises(ResponseValidationError) as e:
        validate_provider(ProviderPrimary, extra)
    assert e.value.code == "response_unexpected_field"
    wrong = json.loads(json.dumps(good))
    wrong["device_count"] = "1"
    with pytest.raises(ResponseValidationError) as e:
        validate_provider(ProviderPrimary, wrong)
    assert e.value.code == "response_wrong_type"
    wrong = json.loads(json.dumps(good))
    wrong["ferrules"][0]["status"] = "fine"
    with pytest.raises(ResponseValidationError):
        validate_provider(ProviderPrimary, wrong)
    wrong = json.loads(json.dumps(good))
    wrong["ferrules"][0]["text"] = 15  # numbers are not silently coerced (leading zeros)
    with pytest.raises(ResponseValidationError):
        validate_provider(ProviderPrimary, wrong)


def test_complete_extraction(truth):
    parts, status = convert(primary_response(truth), truth)
    assert status == ProcessingStatus.COMPLETE
    assert [f.text for f in parts.ferrules.upper] == ["-BAR1-1", "-BAR1-3", "-BAR1-5"]
    assert [f.position for f in parts.ferrules.lower] == [1, 2]
    assert parts.device.device_id.text == "BAR1"
    assert parts.rows.upper == RowState.PRESENT
    ids = [f.observation_id for f in parts.ferrules.all()]
    assert ids == ["f001", "f002", "f003", "f004", "f005"]


@pytest.mark.parametrize("value", ["-BAR1-15", "bar1-15", "X1:15/A", "-K2.3-01A", "0015"])
def test_text_preserved_exactly(truth, value):
    parts, _ = convert(primary_response(truth, texts={"-BAR1-15": value}), truth)
    assert parts.ferrules.lower[0].text == value


def test_placeholder_and_whitespace(truth):
    assert clean_text("  -X1 ") == ("-X1", ["text_whitespace_trimmed"])
    assert clean_text("unknown") == (None, ["text_placeholder"])
    assert clean_text("–BAR1–15")[1] == ["text_non_ascii"]  # typographic dash preserved, flagged
    assert clean_text("–BAR1–15")[0] == "–BAR1–15"


def test_contradictory_status_flagged_not_repaired(truth):
    parts, status = convert(primary_response(truth, texts={"-BAR1-1": None}), truth)
    f = parts.ferrules.upper[0]
    assert f.text is None and f.status == ObservationStatus.AMBIGUOUS
    assert "status_text_contradiction" in f.flags
    assert status == ProcessingStatus.REVIEW_REQUIRED
    parts, _ = convert(primary_response(truth, statuses={"-BAR1-1": "unreadable"}), truth)
    f = parts.ferrules.upper[0]
    assert f.text == "-BAR1-1" and f.status == ObservationStatus.AMBIGUOUS


def test_unreadable_gives_partial(truth):
    parts, status = convert(primary_response(truth, texts={"-BAR1-3": None}, statuses={"-BAR1-3": "unreadable"}),
                            truth)
    assert status == ProcessingStatus.PARTIAL
    assert parts.ferrules.upper[1].text is None


def test_invalid_geometry_kept_and_flagged(truth):
    extra = [{"text": "-BAR1-9", "box": [900, 100, 800, 200], "row": "lower", "status": "ok"}]
    parts, status = convert(primary_response(truth, extra_ferrules=extra), truth)
    bad = [f for f in parts.ferrules.all() if f.text == "-BAR1-9"][0]
    assert bad.bbox is None and bad.status == ObservationStatus.INVALID_GEOMETRY and bad.position is None
    assert status == ProcessingStatus.REVIEW_REQUIRED


def test_multiple_devices_and_missing_device(truth):
    _, status = convert(primary_response(truth, device_count=2), truth)
    assert status == ProcessingStatus.REVIEW_REQUIRED
    data = primary_response(truth)
    data["device"] = None
    parts, status = convert(data, truth)
    assert parts.device is None and status == ProcessingStatus.REVIEW_REQUIRED
    assert any(i.code == "device_not_detected" for i in parts.issues)


def test_device_id_not_found_is_partial(truth):
    data = primary_response(truth)
    data["device"]["id_text"], data["device"]["id_box"], data["device"]["id_status"] = None, None, "not_found"
    parts, status = convert(data, truth)
    assert parts.device.device_id.status == ObservationStatus.NOT_FOUND
    assert status == ProcessingStatus.PARTIAL


def test_row_conflict_moves_to_unassigned(truth):
    data = primary_response(truth)
    data["ferrules"][0]["row"] = "lower"  # geometrically upper
    parts, status = convert(data, truth)
    assert len(parts.ferrules.unassigned) == 1
    f = parts.ferrules.unassigned[0]
    assert f.row_source == "conflict" and f.position is None and "row_conflict" in f.flags
    assert status == ProcessingStatus.REVIEW_REQUIRED


def test_unassigned_resolved_by_geometry(truth):
    data = primary_response(truth)
    data["ferrules"][3]["row"] = "unassigned"  # geometrically lower (below the device)
    parts, status = convert(data, truth)
    assert len(parts.ferrules.lower) == 2 and not parts.ferrules.unassigned
    assert any(f.row_source == "geometry" for f in parts.ferrules.lower)
    assert status == ProcessingStatus.COMPLETE


def test_suspected_duplicate(truth):
    dup = dict(primary_response(truth)["ferrules"][0])
    parts, status = convert(primary_response(truth, extra_ferrules=[dup]), truth)
    assert sum("suspected_duplicate" in f.flags for f in parts.ferrules.all()) == 2
    assert status == ProcessingStatus.REVIEW_REQUIRED


def test_row_states(truth):
    _, status = convert(primary_response(truth, rows={"upper": "empty", "lower": "present"}), truth)
    assert status == ProcessingStatus.REVIEW_REQUIRED  # empty contradicts detections
    rgb, t2 = make_device_image(upper=[])
    parts, status = convert(primary_response(t2), t2)
    assert parts.rows.upper == RowState.EMPTY and status == ProcessingStatus.COMPLETE
    assert any(i.code == "row_reported_empty" and i.severity.value == "info" for i in parts.issues)
    _, status = convert(primary_response(truth, rows={"upper": "partially_visible", "lower": "present"}), truth)
    assert status == ProcessingStatus.PARTIAL


def test_no_ferrules_is_not_absence(truth):
    data = primary_response(truth, rows={"upper": "unknown", "lower": "unknown"})
    data["ferrules"] = []
    parts, status = convert(data, truth)
    assert status == ProcessingStatus.PARTIAL
    assert any(i.code == "no_ferrules_detected" for i in parts.issues)


def test_too_many_ferrules_rejected(truth):
    data = primary_response(truth)
    data["ferrules"] = data["ferrules"] * 40
    with pytest.raises(ResponseValidationError):
        convert(data, truth)
