import math

import pytest

from inspection_engine.coordinates import (
    FrameTransform,
    ProviderBoxConvention,
    box_to_source,
    expand_box,
    iou,
    provider_box_to_crop,
    provider_box_to_frame,
    to_pixel_box,
    validate_pixel_box,
)
from inspection_engine.exceptions import GeometryError

YX = ProviderBoxConvention(order="yxyx", scale=1000)
XY = ProviderBoxConvention(order="xyxy", scale=1000)
PX = ProviderBoxConvention(order="xyxy", scale=None)


def test_yxyx_normalised_to_pixels():
    box, flags = provider_box_to_crop([100, 200, 500, 600], YX, FrameTransform.identity(1000, 2000), 1000, 2000)
    assert box == (200, 200, 600, 1000) and flags == []


def test_xyxy_ordering():
    box, _ = provider_box_to_crop([100, 200, 500, 600], XY, FrameTransform.identity(1000, 2000), 1000, 2000)
    assert box == (100, 400, 500, 1200)


def test_pixel_convention():
    box, _ = provider_box_to_crop([10, 20, 30, 40], PX, FrameTransform.identity(100, 100), 100, 100)
    assert box == (10, 20, 30, 40)


def test_resize_transform_maps_back_to_full_resolution():
    t = FrameTransform.identity(4000, 3000).then_resize(2000, 1500)
    box, _ = provider_box_to_crop([500, 500, 1000, 1000], YX, t, 4000, 3000)
    assert box == (2000, 1500, 4000, 3000)


def test_roi_crop_and_pad_compose():
    t = FrameTransform.identity(1000, 1000).then_crop((100, 200, 300, 400)).then_resize(400, 400).then_pad(10, 10, 10, 10)
    # (10,10) in the padded frame is the ROI origin (100,200) in crop pixels
    x0, y0, x1, y1 = t.to_crop((10, 10, 410, 410))
    assert (round(x0, 6), round(y0, 6), round(x1, 6), round(y1, 6)) == (100, 200, 300, 400)
    back = t.from_crop((100, 200, 300, 400))
    assert tuple(round(v, 6) for v in back) == (10, 10, 410, 410)
    assert len(t.steps) == 4


def test_floor_ceil_never_shrinks():
    assert to_pixel_box((10.2, 10.7, 20.1, 20.9), 100, 100) == (10, 10, 21, 21)
    assert to_pixel_box((10.0000000001, 10, 20, 20), 100, 100) == (10, 10, 20, 20)


@pytest.mark.parametrize("raw,code", [
    (None, "box_missing"), ([1, 2, 3], "box_wrong_length"), ([1, 2, 3, "x"], "box_non_numeric"),
    ([1, 2, 3, True], "box_non_numeric"), ([0, 0, math.nan, 10], "box_non_finite"),
    ([0, 0, math.inf, 10], "box_non_finite"), ([500, 500, 100, 900], "box_inverted_or_empty"),
    ([100, 100, 100, 200], "box_inverted_or_empty"), ([0, 0, 1100, 500], "box_out_of_bounds"),
    ([-50, 0, 100, 100], "box_out_of_bounds"),
])
def test_invalid_provider_boxes_rejected(raw, code):
    with pytest.raises(GeometryError) as e:
        provider_box_to_frame(raw, YX, 1000, 1000, tolerance=5)
    assert e.value.code == code


def test_small_excursion_clipped_and_flagged():
    box, flags = provider_box_to_frame([-3, 0, 1003, 500], YX, 1000, 1000, tolerance=5)
    assert flags == ["box_clipped_within_tolerance"]
    assert box == (0.0, 0.0, 500.0, 1000.0)


def test_validate_pixel_box():
    assert validate_pixel_box([0, 0, 10, 10], 10, 10) == (0, 0, 10, 10)
    for bad in ([0, 0, 11, 10], [5, 0, 5, 10], [0.0, 0, 10, 10], [-1, 0, 5, 5]):
        with pytest.raises(GeometryError):
            validate_pixel_box(bad, 10, 10)


def test_source_mapping_matches_phase2():
    assert box_to_source((1, 2, 3, 4), 100, 50) == (101, 52, 103, 54)


def test_expand_and_iou():
    assert expand_box((10, 10, 20, 20), 0.5, 2, 25, 100) == (5, 5, 25, 25)
    assert iou((0, 0, 10, 10), (0, 0, 10, 10)) == 1.0
    assert iou((0, 0, 10, 10), (10, 10, 20, 20)) == 0.0
