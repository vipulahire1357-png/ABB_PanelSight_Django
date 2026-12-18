import numpy as np
import pytest

from inspection_engine.coordinates import intersection
from inspection_engine.exceptions import MarkerMappingError
from inspection_engine.set_of_mark import (
    MarkTarget,
    assign_markers,
    render,
    validate_response_marker,
)


def image():
    return np.full((300, 400, 3), 200, np.uint8)


def test_deterministic_numbering():
    assert assign_markers(["f003", "f001", "d-id"]) == {1: "d-id", 2: "f001", 3: "f003"}
    with pytest.raises(MarkerMappingError):
        assign_markers(["f1", "f1"])


def test_render_preserves_original_and_avoids_object_interiors():
    rgb = image()
    before = rgb.copy()
    targets = [MarkTarget(1, "f001", (50, 100, 120, 160)), MarkTarget(2, "f002", (200, 100, 270, 160))]
    out = render(rgb, targets)
    assert np.array_equal(rgb, before)  # original untouched
    assert out.mapping == {1: "f001", 2: "f002"}
    for t in targets:
        x0, y0, x1, y1 = t.box
        assert np.array_equal(out.rgb[y0:y1, x0:x1], rgb[y0:y1, x0:x1])  # nothing drawn over object text
        for lb in out.label_boxes.values():
            assert intersection(lb, t.box) == 0
    assert not out.flags
    assert not np.array_equal(out.rgb, rgb)


def test_invalid_targets_rejected():
    rgb = image()
    with pytest.raises(MarkerMappingError):
        render(rgb, [MarkTarget(1, "a", (0, 0, 10, 10)), MarkTarget(1, "b", (20, 20, 30, 30))])
    with pytest.raises(MarkerMappingError):
        render(rgb, [MarkTarget(1, "a", (0, 0, 10, 10)), MarkTarget(2, "a", (20, 20, 30, 30))])
    with pytest.raises(MarkerMappingError):
        render(rgb, [MarkTarget(1, "a", (0, 0, 500, 10))])
    with pytest.raises(MarkerMappingError):
        render(rgb, [MarkTarget(1, "a", (0, 0, 100, 100)), MarkTarget(2, "b", (5, 5, 100, 100))])


def test_response_marker_validation():
    assert validate_response_marker(3, 3, {3: "f002"}) == "f002"
    with pytest.raises(MarkerMappingError):
        validate_response_marker(3, 2, {3: "f002"})
