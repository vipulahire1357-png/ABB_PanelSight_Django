"""Coordinate conventions and deterministic transformations.

Canonical engine frame: the full-resolution Phase 2 cropped image.
Origin top-left, x rightward, y downward. Boxes are integer pixel edges
``[xmin, ymin, xmax, ymax]`` with exclusive right/bottom edges, identical to the
Phase 2 ``IMAGE_ACQUISITION_CONTRACT``. Pixel centres lie at half-integer coordinates.

Provider coordinates (e.g. ``[ymin, xmin, ymax, xmax]`` normalised to 0-1000 relative to
the image *as sent*) are converted here only through an explicit ``ProviderBoxConvention``.
Every derivative image (resized, ROI-cropped, padded, overlaid) carries a ``FrameTransform``
mapping its pixel frame back to the canonical crop frame.
"""
from __future__ import annotations

import math
from typing import Any, Literal, Sequence

from pydantic import BaseModel, ConfigDict, Field

from .exceptions import GeometryError

Box = tuple[int, int, int, int]
FloatBox = tuple[float, float, float, float]

CANONICAL_CONVENTION = {
    "frame": "phase2_crop",
    "origin": "top_left",
    "x_axis": "right",
    "y_axis": "down",
    "box_format": "xmin_ymin_xmax_ymax",
    "units": "integer_pixels",
    "right_bottom_exclusive": True,
}


class ProviderBoxConvention(BaseModel):
    """How a provider encodes boxes. Isolated to provider adapters."""
    model_config = ConfigDict(frozen=True, extra="forbid")

    order: Literal["yxyx", "xyxy"] = "yxyx"
    scale: float | None = Field(1000.0, gt=0)  # None = pixel coordinates of the sent image


class FrameTransform(BaseModel):
    """Affine map from a derivative image frame to the canonical crop frame.

    ``crop_x = x * scale_x + offset_x`` and ``crop_y = y * scale_y + offset_y``.
    Padding is a negative offset contribution; ROI cropping is a positive offset;
    resizing changes the scale.
    """
    model_config = ConfigDict(frozen=True, extra="forbid")

    scale_x: float = 1.0
    scale_y: float = 1.0
    offset_x: float = 0.0
    offset_y: float = 0.0
    width: int  # derivative frame width in pixels
    height: int  # derivative frame height in pixels
    steps: tuple[str, ...] = ()

    @classmethod
    def identity(cls, width: int, height: int) -> "FrameTransform":
        return cls(width=width, height=height, steps=("identity",))

    def then_resize(self, new_width: int, new_height: int) -> "FrameTransform":
        """The derivative image was resized from (width, height) to (new_width, new_height)."""
        sx = self.width / new_width
        sy = self.height / new_height
        return FrameTransform(scale_x=self.scale_x * sx, scale_y=self.scale_y * sy,
                              offset_x=self.offset_x, offset_y=self.offset_y,
                              width=new_width, height=new_height,
                              steps=self.steps + (f"resize:{self.width}x{self.height}->{new_width}x{new_height}",))

    def then_crop(self, box: Sequence[int]) -> "FrameTransform":
        """A sub-region ``box`` (in this derivative frame) was cropped out."""
        x0, y0, x1, y1 = box
        return FrameTransform(scale_x=self.scale_x, scale_y=self.scale_y,
                              offset_x=self.offset_x + x0 * self.scale_x,
                              offset_y=self.offset_y + y0 * self.scale_y,
                              width=x1 - x0, height=y1 - y0,
                              steps=self.steps + (f"crop:{x0},{y0},{x1},{y1}",))

    def then_pad(self, left: int, top: int, right: int, bottom: int) -> "FrameTransform":
        return FrameTransform(scale_x=self.scale_x, scale_y=self.scale_y,
                              offset_x=self.offset_x - left * self.scale_x,
                              offset_y=self.offset_y - top * self.scale_y,
                              width=self.width + left + right, height=self.height + top + bottom,
                              steps=self.steps + (f"pad:{left},{top},{right},{bottom}",))

    def to_crop(self, box: Sequence[float]) -> FloatBox:
        x0, y0, x1, y1 = box
        return (x0 * self.scale_x + self.offset_x, y0 * self.scale_y + self.offset_y,
                x1 * self.scale_x + self.offset_x, y1 * self.scale_y + self.offset_y)

    def from_crop(self, box: Sequence[float]) -> FloatBox:
        x0, y0, x1, y1 = box
        return ((x0 - self.offset_x) / self.scale_x, (y0 - self.offset_y) / self.scale_y,
                (x1 - self.offset_x) / self.scale_x, (y1 - self.offset_y) / self.scale_y)


def _finite_number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GeometryError("Box coordinate is not a number.", code="box_non_numeric")
    f = float(value)
    if not math.isfinite(f):
        raise GeometryError("Box coordinate is not finite.", code="box_non_finite")
    return f


def provider_box_to_frame(raw: Any, convention: ProviderBoxConvention, frame_width: int,
                          frame_height: int, tolerance: float = 5.0) -> tuple[FloatBox, list[str]]:
    """Convert a raw provider box to float ``[x0, y0, x1, y1]`` in the sent-image pixel frame.

    Values within ``tolerance`` (in provider units) outside the valid range are clipped and
    reported with the ``box_clipped_within_tolerance`` flag. Larger excursions, inverted or
    empty boxes are rejected with ``GeometryError``. No other repair is attempted.
    """
    if raw is None:
        raise GeometryError("Box is missing.", code="box_missing")
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        raise GeometryError("Box must have exactly four values.", code="box_wrong_length")
    values = [_finite_number(v) for v in raw]
    if convention.order == "yxyx":
        y0, x0, y1, x1 = values
    else:
        x0, y0, x1, y1 = values
    limit_x = convention.scale if convention.scale is not None else float(frame_width)
    limit_y = convention.scale if convention.scale is not None else float(frame_height)
    tol_x = tolerance if convention.scale is not None else tolerance * frame_width / 1000.0
    tol_y = tolerance if convention.scale is not None else tolerance * frame_height / 1000.0
    flags: list[str] = []
    for v, lim, tol in ((x0, limit_x, tol_x), (x1, limit_x, tol_x), (y0, limit_y, tol_y), (y1, limit_y, tol_y)):
        if v < -tol or v > lim + tol:
            raise GeometryError("Box is materially outside the image.", code="box_out_of_bounds")
    clipped = (min(max(x0, 0.0), limit_x), min(max(y0, 0.0), limit_y),
               min(max(x1, 0.0), limit_x), min(max(y1, 0.0), limit_y))
    if clipped != (x0, y0, x1, y1):
        flags.append("box_clipped_within_tolerance")
    x0, y0, x1, y1 = clipped
    if x0 >= x1 or y0 >= y1:
        raise GeometryError("Box is inverted or has zero area.", code="box_inverted_or_empty")
    if convention.scale is not None:
        fx, fy = frame_width / convention.scale, frame_height / convention.scale
        return (x0 * fx, y0 * fy, x1 * fx, y1 * fy), flags
    return (x0, y0, x1, y1), flags


def to_pixel_box(box: Sequence[float], width: int, height: int) -> Box:
    """Float edges -> integer half-open box. Floor min edges and ceil max edges.

    Rounding to 6 decimals first removes floating-point noise so exact integers stay exact.
    The result is clipped to the frame and must remain non-empty.
    """
    x0, y0, x1, y1 = (round(float(v), 6) for v in box)
    px0, py0 = max(0, math.floor(x0)), max(0, math.floor(y0))
    px1, py1 = min(width, math.ceil(x1)), min(height, math.ceil(y1))
    if px0 >= px1 or py0 >= py1:
        raise GeometryError("Box collapses to zero area in pixel space.", code="box_inverted_or_empty")
    return (px0, py0, px1, py1)


def provider_box_to_crop(raw: Any, convention: ProviderBoxConvention, transform: FrameTransform,
                         crop_width: int, crop_height: int, tolerance: float = 5.0) -> tuple[Box, list[str]]:
    """Provider box in a derivative image -> canonical integer crop box."""
    frame_box, flags = provider_box_to_frame(raw, convention, transform.width, transform.height, tolerance)
    crop_box = transform.to_crop(frame_box)
    return to_pixel_box(crop_box, crop_width, crop_height), flags


def validate_pixel_box(box: Any, width: int, height: int) -> Box:
    """Strictly validate a canonical box: four ints, non-empty, within the frame."""
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        raise GeometryError("Box must have four values.", code="box_wrong_length")
    if any(type(v) is not int for v in box):
        raise GeometryError("Canonical boxes use integer pixels.", code="box_non_integer")
    x0, y0, x1, y1 = box
    if x0 < 0 or y0 < 0 or x1 > width or y1 > height:
        raise GeometryError("Box is outside the crop.", code="box_out_of_bounds")
    if x0 >= x1 or y0 >= y1:
        raise GeometryError("Box is inverted or empty.", code="box_inverted_or_empty")
    return (x0, y0, x1, y1)


def box_to_source(box: Sequence[int], crop_x: int, crop_y: int) -> Box:
    """Crop-frame box -> Phase 2 normalized source frame (same as Phase 2 ``box_to_source``)."""
    x0, y0, x1, y1 = box
    return (x0 + crop_x, y0 + crop_y, x1 + crop_x, y1 + crop_y)


def expand_box(box: Sequence[int], ratio: float, min_px: int, width: int, height: int) -> Box:
    """Grow a box by ``ratio`` of its size (at least ``min_px``) on each side, clipped to the frame."""
    x0, y0, x1, y1 = box
    dx = max(min_px, int(math.ceil((x1 - x0) * ratio)))
    dy = max(min_px, int(math.ceil((y1 - y0) * ratio)))
    return (max(0, x0 - dx), max(0, y0 - dy), min(width, x1 + dx), min(height, y1 + dy))


def area(box: Sequence[float]) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def intersection(a: Sequence[float], b: Sequence[float]) -> float:
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def iou(a: Sequence[float], b: Sequence[float]) -> float:
    inter = intersection(a, b)
    union = area(a) + area(b) - inter
    return inter / union if union > 0 else 0.0


def center(box: Sequence[float]) -> tuple[float, float]:
    return ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)


def to_opencv_corners(box: Sequence[int]) -> tuple[tuple[int, int], tuple[int, int]]:
    """Half-open box -> inclusive OpenCV rectangle corners."""
    x0, y0, x1, y1 = box
    return (int(x0), int(y0)), (int(x1) - 1, int(y1) - 1)
