"""Phase 2 acquisition contract compatibility, hash, dimension and limit validation."""
import dataclasses
import hashlib

import pytest

from inspection_engine.config import ImageLimits
from inspection_engine.contracts import (
    InferenceOptions,
    acquisition_from_output,
    engine_input_from_acquisition,
    validate_engine_input,
)
from inspection_engine.exceptions import InputValidationError
from inspection_engine.testing import acquisition_dict, make_device_image, png_bytes


def _make(width=300, height=400, **kw):
    rgb, _ = make_device_image(width, height)
    png = png_bytes(rgb)
    return png, acquisition_dict(png, width, height, **kw)


def test_dict_with_tuples_and_lists_is_accepted():
    png, acq = _make()
    item = engine_input_from_acquisition(acq, png, authorization_scope="u:1")
    assert item.acquisition.crop.width == 300
    acq_lists = dict(acq)
    acq_lists["source"] = dict(acq["source"])
    acq_lists["source"]["orientation"] = {"exif": 1, "original_to_normalized": [[1, 0, 0], [0, 1, 0]]}
    acq_lists["quality_warnings"] = ["Image may be blurred."]
    assert engine_input_from_acquisition(acq_lists, png, authorization_scope=None).acquisition.quality_warnings


def test_phase2_dataclass_shape_with_as_dict_is_accepted():
    png, acq = _make()

    @dataclasses.dataclass(frozen=True)
    class FakeAcquisitionOutput:  # mimics common.image_acquisition.contracts.AcquisitionOutput
        data: dict

        def as_dict(self):
            return self.data

    meta = acquisition_from_output(FakeAcquisitionOutput(acq))
    assert meta.schema_version == "1.0"


def test_validates_good_input():
    png, acq = _make()
    image = validate_engine_input(engine_input_from_acquisition(acq, png, authorization_scope="u"), ImageLimits())
    assert (image.width, image.height) == (300, 400)
    assert not image.rgb.flags.writeable


@pytest.mark.parametrize("field,value,code", [
    ("schema_version", "2.0", "acquisition_schema_unsupported"),
])
def test_unsupported_schema(field, value, code):
    png, acq = _make()
    acq[field] = value
    with pytest.raises(InputValidationError) as e:
        engine_input_from_acquisition(acq, png, authorization_scope=None)
    assert e.value.code == code


def test_not_prepared_rejected():
    png, acq = _make()
    acq["status"] = "uploaded"
    item = engine_input_from_acquisition(acq, png, authorization_scope=None)
    with pytest.raises(InputValidationError) as e:
        validate_engine_input(item, ImageLimits())
    assert e.value.code == "acquisition_not_prepared"


def test_tampered_bytes_rejected():
    png, acq = _make()
    tampered = png[:-20] + bytes(20)
    item = engine_input_from_acquisition(acq, tampered, authorization_scope=None)
    with pytest.raises(InputValidationError) as e:
        validate_engine_input(item, ImageLimits())
    assert e.value.code == "image_hash_mismatch"


def test_dimension_mismatch_rejected():
    png, acq = _make()
    acq["crop_dimensions"] = {"width": 301, "height": 400}
    acq["crop"]["width"] = 301
    item = engine_input_from_acquisition(acq, png, authorization_scope=None)
    with pytest.raises(InputValidationError) as e:
        validate_engine_input(item, ImageLimits())
    assert e.value.code == "image_dimensions_mismatch"


def test_crop_and_dimensions_disagree():
    png, acq = _make()
    acq["crop"]["width"] = 250
    item = engine_input_from_acquisition(acq, png, authorization_scope=None)
    with pytest.raises(InputValidationError) as e:
        validate_engine_input(item, ImageLimits())
    assert e.value.code == "crop_dimensions_mismatch"


def test_limits_enforced():
    png, acq = _make()
    item = engine_input_from_acquisition(acq, png, authorization_scope=None)
    with pytest.raises(InputValidationError) as e:
        validate_engine_input(item, ImageLimits(max_bytes=100))
    assert e.value.code == "image_too_large"
    with pytest.raises(InputValidationError) as e:
        validate_engine_input(item, ImageLimits(max_pixels=1000))
    assert e.value.code == "image_too_large"
    with pytest.raises(InputValidationError) as e:
        validate_engine_input(item, ImageLimits(min_side=500))
    assert e.value.code == "image_too_small"


def test_non_png_rejected():
    import io

    from PIL import Image
    rgb, _ = make_device_image(300, 400)
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, "JPEG")
    data = buf.getvalue()
    acq = acquisition_dict(data, 300, 400)
    item = engine_input_from_acquisition(acq, data, authorization_scope=None)
    with pytest.raises(InputValidationError) as e:
        validate_engine_input(item, ImageLimits())
    assert e.value.code == "image_not_png"


def test_bad_hash_format_and_extra_fields_rejected():
    png, acq = _make()
    bad = dict(acq, cropped_sha256=hashlib.sha256(png).hexdigest().upper())
    with pytest.raises(InputValidationError):
        engine_input_from_acquisition(bad, png, authorization_scope=None)
    extra = dict(acq, unexpected=1)
    with pytest.raises(InputValidationError):
        engine_input_from_acquisition(extra, png, authorization_scope=None)


def test_context_must_be_json_and_bounded():
    png, acq = _make()
    with pytest.raises(InputValidationError):
        engine_input_from_acquisition(acq, png, authorization_scope=None, context={"x": object()})
    with pytest.raises(InputValidationError):
        engine_input_from_acquisition(acq, png, authorization_scope=None, context={"x": "y" * 20000})
    item = engine_input_from_acquisition(acq, png, authorization_scope=None, context={"job": 7},
                                         options=InferenceOptions(purpose="golden_reference"))
    assert item.context == {"job": 7} and item.options.purpose == "golden_reference"


def test_undecodable_png_rejected():
    data = b"\x89PNG\r\n\x1a\n" + b"garbage" * 10
    acq = acquisition_dict(data, 300, 400)
    item = engine_input_from_acquisition(acq, data, authorization_scope=None)
    with pytest.raises(InputValidationError) as e:
        validate_engine_input(item, ImageLimits())
    assert e.value.code == "image_undecodable"
