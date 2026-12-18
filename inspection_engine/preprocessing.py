"""Outbound derivative image preparation (Technique 1: tight ROI cropping).

The validated Phase 2 crop array is read-only. Every function returns a new derivative
image together with a ``FrameTransform`` back to canonical crop pixels.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

import cv2
import numpy as np

from .config import OutboundProfile
from .coordinates import FrameTransform

MIME = {"png": "image/png", "jpeg": "image/jpeg", "webp": "image/webp"}


@dataclass(frozen=True)
class OutboundImage:
    data: bytes = field(repr=False)
    mime_type: str
    width: int
    height: int
    transform: FrameTransform
    sha256: str
    profile: str

    @property
    def filename(self) -> str:
        return "image." + {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}[self.mime_type]


def encode(rgb: np.ndarray, profile: OutboundProfile) -> tuple[bytes, str]:
    bgr = cv2.cvtColor(np.ascontiguousarray(rgb), cv2.COLOR_RGB2BGR)
    if profile.format == "png":
        ok, buf = cv2.imencode(".png", bgr, [cv2.IMWRITE_PNG_COMPRESSION, profile.png_compress_level])
    elif profile.format == "jpeg":
        ok, buf = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, profile.jpeg_quality])
    else:
        ok, buf = cv2.imencode(".webp", bgr, [cv2.IMWRITE_WEBP_QUALITY, profile.jpeg_quality])
    if not ok:  # pragma: no cover - OpenCV failure
        raise RuntimeError("Image encoding failed.")
    return buf.tobytes(), MIME[profile.format]


def resize(rgb: np.ndarray, width: int, height: int) -> np.ndarray:
    h, w = rgb.shape[:2]
    if (w, h) == (width, height):
        return rgb
    interp = cv2.INTER_AREA if width * height < w * h else cv2.INTER_CUBIC
    return cv2.resize(rgb, (width, height), interpolation=interp)


def fit_long_side(width: int, height: int, max_long_side: int | None) -> tuple[int, int]:
    if max_long_side is None or max(width, height) <= max_long_side:
        return width, height
    scale = max_long_side / max(width, height)
    return max(1, round(width * scale)), max(1, round(height * scale))


def prepare_outbound(rgb: np.ndarray, profile: OutboundProfile,
                     transform: FrameTransform | None = None) -> OutboundImage:
    """Encode (and if configured, downscale) an image for the provider. Never upsamples."""
    h, w = rgb.shape[:2]
    transform = transform or FrameTransform.identity(w, h)
    nw, nh = fit_long_side(w, h, profile.max_long_side)
    out = resize(rgb, nw, nh)
    if (nw, nh) != (w, h):
        transform = transform.then_resize(nw, nh)
    data, mime = encode(out, profile)
    return OutboundImage(data, mime, nw, nh, transform, hashlib.sha256(data).hexdigest(), profile.name)


def extract_region(rgb: np.ndarray, box: tuple[int, int, int, int],
                   transform: FrameTransform | None = None) -> tuple[np.ndarray, FrameTransform]:
    """Copy a sub-region. ``box`` is in the frame of ``rgb`` (canonical crop if no transform)."""
    h, w = rgb.shape[:2]
    transform = transform or FrameTransform.identity(w, h)
    x0, y0, x1, y1 = box
    region = np.array(rgb[y0:y1, x0:x1], copy=True)
    return region, transform.then_crop(box)


def scale_roi(region: np.ndarray, transform: FrameTransform, min_short_side: int,
              max_long_side: int) -> tuple[np.ndarray, FrameTransform]:
    """Upscale small ROIs so text remains legible to the model; cap very large ROIs."""
    h, w = region.shape[:2]
    scale = 1.0
    if min(w, h) < min_short_side:
        scale = min_short_side / min(w, h)
    if max(w, h) * scale > max_long_side:
        scale = max_long_side / max(w, h)
    if abs(scale - 1.0) < 1e-9:
        return region, transform
    nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
    return resize(region, nw, nh), transform.then_resize(nw, nh)


def region_quality(rgb: np.ndarray, box: tuple[int, int, int, int]) -> dict[str, float]:
    """Deterministic local quality measurements used to gate presence assessment."""
    x0, y0, x1, y1 = box
    gray = cv2.cvtColor(np.ascontiguousarray(rgb[y0:y1, x0:x1]), cv2.COLOR_RGB2GRAY)
    if gray.size == 0:
        return {"laplacian_variance": 0.0, "mean_luminance": 0.0, "dark_fraction": 1.0, "bright_fraction": 0.0,
                "black_fraction": 1.0, "saturated_fraction": 0.0}
    return {
        "laplacian_variance": float(cv2.Laplacian(gray, cv2.CV_64F).var()),
        "mean_luminance": float(gray.mean()),
        "dark_fraction": float((gray <= 30).mean()),
        "bright_fraction": float((gray >= 225).mean()),
        "black_fraction": float((gray <= 5).mean()),
        "saturated_fraction": float((gray >= 254).mean()),
    }
