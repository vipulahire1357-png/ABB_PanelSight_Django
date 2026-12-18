"""Offline helpers for tests, examples and the benchmark harness.

Synthetic images only. No network access and no industrial data.
"""
from __future__ import annotations

import hashlib
import io
import uuid
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np
from PIL import Image

from .contracts import InferenceOptions, engine_input_from_acquisition


@dataclass
class SyntheticTruth:
    width: int
    height: int
    device_box: tuple[int, int, int, int]
    device_id: str
    device_id_box: tuple[int, int, int, int]
    upper: list[tuple[str, tuple[int, int, int, int]]] = field(default_factory=list)
    lower: list[tuple[str, tuple[int, int, int, int]]] = field(default_factory=list)


def make_device_image(width: int = 900, height: int = 1100, device_id: str = "BAR1",
                      upper: list[str] | None = None, lower: list[str] | None = None,
                      seed: int = 0) -> tuple[np.ndarray, SyntheticTruth]:
    """Draw a device body, an ID label and labelled ferrules above/below it."""
    upper = ["-BAR1-1", "-BAR1-3", "-BAR1-5"] if upper is None else upper
    lower = ["-BAR1-15", "-BAR1-16"] if lower is None else lower
    rng = np.random.default_rng(seed)
    img = np.full((height, width, 3), 235, np.uint8)
    img = np.clip(img.astype(np.int16) + rng.integers(-6, 7, img.shape), 0, 255).astype(np.uint8)
    dx0, dy0, dx1, dy1 = int(width * 0.2), int(height * 0.3), int(width * 0.8), int(height * 0.7)
    cv2.rectangle(img, (dx0, dy0), (dx1 - 1, dy1 - 1), (90, 90, 95), -1)
    cv2.putText(img, "ACME", (dx0 + 15, dy1 - 20), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (200, 200, 200), 2)
    lx0, ly0 = dx0 + 40, dy0 + 60
    (tw, th), _ = cv2.getTextSize(device_id, cv2.FONT_HERSHEY_SIMPLEX, 1.2, 2)
    label = (lx0, ly0, lx0 + tw + 20, ly0 + th + 24)
    cv2.rectangle(img, label[:2], (label[2] - 1, label[3] - 1), (250, 250, 250), -1)
    cv2.putText(img, device_id, (lx0 + 10, ly0 + th + 12), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 0), 2)
    truth = SyntheticTruth(width, height, (dx0, dy0, dx1, dy1), device_id, label)

    def ferrules(names, y0, y1, out):
        if not names:
            return
        span = (dx1 - dx0) / len(names)
        for i, name in enumerate(names):
            fx0 = int(dx0 + i * span + span * 0.15)
            fx1 = int(dx0 + (i + 1) * span - span * 0.15)
            cv2.rectangle(img, (fx0, y0), (fx1 - 1, y1 - 1), (255, 255, 210), -1)
            cv2.rectangle(img, (fx0, y0), (fx1 - 1, y1 - 1), (60, 60, 60), 1)
            scale = max(0.35, min(0.7, (fx1 - fx0) / (14 * max(1, len(name)))))
            cv2.putText(img, name, (fx0 + 4, (y0 + y1) // 2 + 6), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), 1)
            out.append((name, (fx0, y0, fx1, y1)))

    ferrules(upper, int(height * 0.12), int(height * 0.24), truth.upper)
    ferrules(lower, int(height * 0.76), int(height * 0.88), truth.lower)
    return img, truth


def png_bytes(rgb: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, "PNG", compress_level=3)
    return buf.getvalue()


def acquisition_dict(png: bytes, width: int, height: int, *, crop_x: int = 100, crop_y: int = 50,
                     acquisition_id: str | None = None) -> dict[str, Any]:
    """A Phase 2 ``AcquisitionOutput.as_dict()``-shaped dictionary for a synthetic crop."""
    nw, nh = width + crop_x + 40, height + crop_y + 40
    return {
        "acquisition_id": acquisition_id or str(uuid.uuid4()), "schema_version": "1.0", "method": "upload",
        "source": {"source_image_id": str(uuid.uuid4()), "source_sha256": "a" * 64,
                   "normalized_image_id": str(uuid.uuid4()), "normalized_sha256": "b" * 64,
                   "original_dimensions": {"width": nw, "height": nh},
                   "normalized_dimensions": {"width": nw, "height": nh},
                   "orientation": {"exif": 1, "original_to_normalized": ((1, 0, 0), (0, 1, 0))},
                   "source_format": "PNG"},
        "crop": {"x": crop_x, "y": crop_y, "width": width, "height": height},
        "crop_dimensions": {"width": width, "height": height},
        "cropped_image_id": str(uuid.uuid4()), "cropped_sha256": hashlib.sha256(png).hexdigest(),
        "quality": {"laplacian_variance": 120.5, "mean_luminance": 180.0, "dark_fraction": 0.1,
                    "bright_fraction": 0.05, "sample_dimensions": {"width": min(width, 1024), "height": min(height, 1024)}},
        "quality_warnings": (), "status": "prepared", "created_at": "2026-12-18T00:00:00+00:00",
    }


def synthetic_input(*, scope: str | None = "user:1", options: InferenceOptions | None = None, **kwargs):
    rgb, truth = make_device_image(**kwargs)
    png = png_bytes(rgb)
    acq = acquisition_dict(png, truth.width, truth.height)
    return engine_input_from_acquisition(acq, png, authorization_scope=scope, options=options), truth, rgb


def to_provider_box(box, width: int, height: int, scale: float = 1000.0) -> list[int]:
    """Canonical pixel box -> provider [ymin, xmin, ymax, xmax] normalised integers."""
    x0, y0, x1, y1 = box
    return [round(y0 * scale / height), round(x0 * scale / width), round(y1 * scale / height),
            round(x1 * scale / width)]


def primary_response(truth: SyntheticTruth, *, statuses: dict[str, str] | None = None,
                     texts: dict[str, Any] | None = None, extra_ferrules: list[dict] | None = None,
                     rows: dict[str, str] | None = None, device_count: int = 1) -> dict[str, Any]:
    """Build an ideal provider primary response for a synthetic truth, with optional perturbations."""
    statuses, texts = statuses or {}, texts or {}
    w, h = truth.width, truth.height
    ferrules = []
    for row, items in (("upper", truth.upper), ("lower", truth.lower)):
        for name, box in items:
            ferrules.append({"text": texts.get(name, name), "box": to_provider_box(box, w, h), "row": row,
                             "status": statuses.get(name, "ok")})
    ferrules.extend(extra_ferrules or [])
    return {
        "device": {"box": to_provider_box(truth.device_box, w, h), "visibility": "visible",
                   "id_text": texts.get("__device__", truth.device_id),
                   "id_box": to_provider_box(truth.device_id_box, w, h),
                   "id_status": statuses.get("__device__", "ok")},
        "ferrules": ferrules,
        "rows": rows or {"upper": "present" if truth.upper else "empty", "lower": "present" if truth.lower else "empty"},
        "device_count": device_count, "issues": [],
    }
