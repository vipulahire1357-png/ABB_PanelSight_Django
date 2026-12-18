from .contracts import ImageLimits
from .exceptions import AcquisitionError, ImageLimitError

FORMATS = frozenset({"JPEG", "PNG", "WEBP"})


def validate_size(width: int, height: int, limits: ImageLimits):
    if width < limits.min_side or height < limits.min_side:
        raise AcquisitionError(f"Image must be at least {limits.min_side} pixels on each side.")
    if max(width, height) > limits.max_side or width * height > limits.max_pixels:
        raise ImageLimitError("Decoded image dimensions exceed the configured limit.")


def validate_bytes(data: bytes, limits: ImageLimits):
    if not data:
        raise AcquisitionError("The image is empty.")
    if len(data) > limits.max_bytes:
        raise ImageLimitError("Image exceeds the configured byte limit.")
