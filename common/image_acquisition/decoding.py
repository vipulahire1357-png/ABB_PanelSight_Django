"""Decode untrusted image bytes into an orientation-corrected RGB image."""
import hashlib
import io
import struct
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

from .contracts import Dimensions, ImageLimits, Orientation
from .coordinates import orientation_transform
from .exceptions import AcquisitionError, ImageLimitError
from .validation import FORMATS, validate_bytes, validate_size


@dataclass
class DecodedImage:
    rgb: Image.Image
    original_dimensions: Dimensions
    normalized_dimensions: Dimensions
    orientation: Orientation
    source_format: str
    source_sha256: str


def decode_image(data: bytes, limits: ImageLimits) -> DecodedImage:
    validate_bytes(data, limits)
    try:
        with Image.open(io.BytesIO(data)) as probe:
            fmt = probe.format
            if fmt not in FORMATS:
                raise AcquisitionError("Only JPEG, PNG and WebP images are supported.")
            width, height = probe.size
            validate_size(width, height, limits)
            if getattr(probe, "n_frames", 1) != 1:
                raise AcquisitionError("Animated images are not supported.")
            probe.verify()
        with Image.open(io.BytesIO(data)) as source:
            exif = source.getexif().get(274, 1)
            valid_orientation = type(exif) is int and exif in range(1, 9)
            if not valid_orientation:
                exif = 1
            oriented = ImageOps.exif_transpose(source) if valid_orientation else source.copy()
            try:
                if oriented.mode in ("RGBA", "LA") or "transparency" in oriented.info:
                    rgba = oriented.convert("RGBA")
                    background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                    rgb = Image.alpha_composite(background, rgba).convert("RGB")
                else:
                    rgb = oriented.convert("RGB")
                rgb.info.clear()
            finally:
                oriented.close()
        return DecodedImage(
            rgb=rgb, original_dimensions=Dimensions(width, height),
            normalized_dimensions=Dimensions(*rgb.size),
            orientation=orientation_transform(exif, width, height), source_format=fmt,
            source_sha256=hashlib.sha256(data).hexdigest(),
        )
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ImageLimitError("Decoded image dimensions exceed the configured limit.") from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, EOFError,
            struct.error, OverflowError, TypeError) as exc:
        raise AcquisitionError("The image is corrupt or could not be decoded.") from exc
