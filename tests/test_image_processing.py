import hashlib
import io
from dataclasses import replace

import numpy as np
import pytest
from PIL import Image, ImageOps

from common.image_acquisition.contracts import Crop, Dimensions
from common.image_acquisition.coordinates import (
    box_to_crop,
    box_to_source,
    compose_crops,
    transform_box,
    validate_crop,
)
from common.image_acquisition.cropping import crop_image
from common.image_acquisition.decoding import decode_image
from common.image_acquisition.exceptions import AcquisitionError, CropError, ImageLimitError
from common.image_acquisition.quality import assess_quality
from common.image_acquisition.services import configured_limits
from tests.image_helpers import encode, pattern


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
@pytest.mark.parametrize("size", [(160, 100), (100, 160)])
def test_formats_and_dimensions(fmt, size):
    data = encode(pattern(*size), fmt)
    decoded = decode_image(data, configured_limits())
    assert decoded.rgb.mode == "RGB"
    assert decoded.normalized_dimensions == Dimensions(*size)
    assert decoded.source_format == fmt
    assert decoded.source_sha256 == hashlib.sha256(data).hexdigest()
    decoded.rgb.close()


@pytest.mark.parametrize("orientation", range(1, 9))
def test_exif_orientation_and_edge_transform(orientation):
    exif = Image.Exif()
    exif[274] = orientation
    data = encode(pattern(120, 80), "JPEG", exif=exif, quality=95)
    decoded = decode_image(data, configured_limits())
    with Image.open(io.BytesIO(data)) as raw:
        raw_pixels = np.asarray(raw.convert("RGB")).copy()
        expected = ImageOps.exif_transpose(raw).convert("RGB")
    assert np.array_equal(np.asarray(decoded.rgb), np.asarray(expected))
    w, h = decoded.rgb.size
    assert transform_box((0, 0, 120, 80), decoded.orientation) == (0, 0, w, h)
    (a, b, c), (d, e, f) = decoded.orientation.original_to_normalized
    for x, y in ((0, 0), (119, 79), (23, 42)):
        nx = int(a * (x + .5) + b * (y + .5) + c)
        ny = int(d * (x + .5) + e * (y + .5) + f)
        assert np.array_equal(np.asarray(decoded.rgb)[ny, nx], raw_pixels[y, x])
    if orientation == 6:
        assert transform_box((10, 20, 30, 40), decoded.orientation) == (40, 10, 60, 30)
    decoded.rgb.close()
    expected.close()


def test_exact_crop_and_coordinate_round_trip():
    decoded = decode_image(encode(pattern(160, 100)), configured_limits())
    crop = validate_crop({"x": 12, "y": 9, "width": 80, "height": 60},
                         decoded.normalized_dimensions, 32)
    with crop_image(decoded.rgb, crop) as roi:
        assert np.array_equal(np.asarray(roi), np.asarray(decoded.rgb)[9:69, 12:92])
    box = (15, 12, 30, 22)
    assert box_to_source(box_to_crop(box, crop), crop) == box
    decoded.rgb.close()


def test_secondary_crop_is_mapped_to_source():
    assert compose_crops(Crop(20, 30, 100, 80), Crop(5, 6, 40, 35)) == Crop(25, 36, 40, 35)
    with pytest.raises(CropError):
        compose_crops(Crop(20, 30, 100, 80), Crop(90, 6, 40, 35))


@pytest.mark.parametrize("crop", [
    {"x": -1, "y": 0, "width": 32, "height": 32},
    {"x": 0, "y": 0, "width": 0, "height": 32},
    {"x": 130, "y": 0, "width": 32, "height": 32},
    {"x": 0, "y": 80, "width": 32, "height": 32},
    {"x": True, "y": 0, "width": 32, "height": 32},
    {"x": 0.5, "y": 0, "width": 32, "height": 32}, {},
])
def test_invalid_crop(crop):
    with pytest.raises(CropError):
        validate_crop(crop, Dimensions(160, 100), 32)


def test_reject_invalid_unsupported_and_limits(monkeypatch):
    limits = configured_limits()
    for data in (b"", b"not an image", encode(fmt="BMP"), encode()[:35]):
        with pytest.raises(AcquisitionError):
            decode_image(data, limits)
    with pytest.raises(ImageLimitError):
        decode_image(encode(), replace(limits, max_bytes=10))
    with pytest.raises(ImageLimitError):
        decode_image(encode(), replace(limits, max_pixels=100))
    data = encode()
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 50)
    with pytest.raises(ImageLimitError):
        decode_image(data, limits)


@pytest.mark.parametrize(("color", "warning"), [(0, "dark"), (255, "bright")])
def test_quality_warnings_are_advisory(color, warning):
    image = Image.new("RGB", (120, 100), (color, color, color))
    metrics, warnings = assess_quality(image, configured_limits())
    assert metrics.laplacian_variance == 0
    assert any("blurred" in text for text in warnings)
    assert any(warning in text for text in warnings)
