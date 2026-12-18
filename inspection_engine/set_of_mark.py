"""Set-of-Mark overlay generation (Technique 2).

Thin numbered boxes are drawn on a *copy* of an image. Each marker number maps
deterministically to one observation identifier. Boxes are drawn with a small gap
outside the object so the line never covers the object's text; labels are placed outside
all marked boxes whenever possible.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

import cv2
import numpy as np

from .coordinates import intersection, iou
from .exceptions import MarkerMappingError

OVERLAY_VERSION = "som.v1"
MARK_COLOR = (255, 0, 15)       # ABB red (RGB)
LABEL_BG = (255, 255, 255)
LABEL_FG = (0, 0, 0)


@dataclass(frozen=True)
class MarkTarget:
    marker: int
    observation_id: str
    box: tuple[int, int, int, int]  # in the frame of the image being overlaid


@dataclass(frozen=True)
class SetOfMarkImage:
    rgb: np.ndarray = field(repr=False)
    mapping: dict[int, str]
    overlay_version: str
    label_boxes: dict[int, tuple[int, int, int, int]]
    flags: tuple[str, ...]
    sha256: str


def assign_markers(observation_ids: list[str]) -> dict[int, str]:
    """Deterministic marker numbering: sorted identifiers -> 1..n."""
    if len(set(observation_ids)) != len(observation_ids):
        raise MarkerMappingError("Duplicate observation identifiers cannot be marked.")
    return {i + 1: oid for i, oid in enumerate(sorted(observation_ids))}


def validate_targets(targets: list[MarkTarget], width: int, height: int, max_iou: float = 0.5) -> None:
    markers = [t.marker for t in targets]
    ids = [t.observation_id for t in targets]
    if len(set(markers)) != len(markers):
        raise MarkerMappingError("Marker numbers must be unique.")
    if len(set(ids)) != len(ids):
        raise MarkerMappingError("Each observation may be marked only once.")
    if any(m < 1 for m in markers):
        raise MarkerMappingError("Marker numbers start at 1.")
    for t in targets:
        x0, y0, x1, y1 = t.box
        if x0 < 0 or y0 < 0 or x1 > width or y1 > height or x0 >= x1 or y0 >= y1:
            raise MarkerMappingError(f"Marker [{t.marker}] box is outside the image.")
    for i, a in enumerate(targets):
        for b in targets[i + 1:]:
            if iou(a.box, b.box) > max_iou:
                raise MarkerMappingError(f"Markers [{a.marker}] and [{b.marker}] overlap too much to be unambiguous.")


def _label_size(text: str, scale: float, thickness: int) -> tuple[int, int, int]:
    (tw, th), base = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, thickness)
    return tw, th, base


def render(rgb: np.ndarray, targets: list[MarkTarget], *, gap: int = 3, thickness: int = 1) -> SetOfMarkImage:
    """Render a Set-of-Mark derivative. ``rgb`` is never modified."""
    h, w = rgb.shape[:2]
    validate_targets(targets, w, h)
    canvas = np.array(rgb, copy=True)
    scale = max(0.4, min(1.2, min(w, h) / 500.0))
    text_th = max(1, int(round(scale * 1.5)))
    flags: list[str] = []
    outlines = []
    for t in targets:
        x0, y0, x1, y1 = t.box
        outlines.append((max(0, x0 - gap), max(0, y0 - gap), min(w, x1 + gap), min(h, y1 + gap)))
    placed: dict[int, tuple[int, int, int, int]] = {}
    for t, (ox0, oy0, ox1, oy1) in zip(targets, outlines):
        cv2.rectangle(canvas, (ox0, oy0), (ox1 - 1, oy1 - 1), MARK_COLOR, thickness, cv2.LINE_AA)
    for t, (ox0, oy0, ox1, oy1) in zip(targets, outlines):
        label = f"[{t.marker}]"
        tw, th, base = _label_size(label, scale, text_th)
        lw, lh = tw + 4, th + base + 4
        candidates = [
            (ox0, oy0 - lh), (ox0, oy1), (ox1, oy0), (ox0 - lw, oy0),
            (ox1 - lw, oy0 - lh), (ox1 - lw, oy1),
        ]
        chosen = None
        for cx, cy in candidates:
            box = (cx, cy, cx + lw, cy + lh)
            if box[0] < 0 or box[1] < 0 or box[2] > w or box[3] > h:
                continue
            if any(intersection(box, tb.box) > 0 for tb in targets):
                continue
            if any(intersection(box, other) > 0 for other in placed.values()):
                continue
            chosen = box
            break
        if chosen is None:
            raise MarkerMappingError("No unobstructed location for the marker label.")
        placed[t.marker] = chosen
        x0, y0, x1, y1 = chosen
        cv2.rectangle(canvas, (x0, y0), (x1 - 1, y1 - 1), LABEL_BG, -1)
        cv2.rectangle(canvas, (x0, y0), (x1 - 1, y1 - 1), MARK_COLOR, 1)
        cv2.putText(canvas, label, (x0 + 2, y1 - base - 2), cv2.FONT_HERSHEY_SIMPLEX, scale, LABEL_FG,
                    text_th, cv2.LINE_AA)
    # Outlines at an image edge or near a neighbour may touch an object.
    for target in targets:
        x0, y0, x1, y1 = target.box
        canvas[y0:y1, x0:x1] = rgb[y0:y1, x0:x1]
    mapping = {t.marker: t.observation_id for t in targets}
    digest = hashlib.sha256(canvas.tobytes()).hexdigest()
    canvas.setflags(write=False)
    return SetOfMarkImage(canvas, mapping, OVERLAY_VERSION, placed, tuple(flags), digest)


def validate_response_marker(expected_marker: int, returned_marker: int, mapping: dict[int, str]) -> str:
    """Ensure the provider answered for the referenced marker; return its observation id."""
    if returned_marker != expected_marker:
        raise MarkerMappingError(f"Provider answered for marker [{returned_marker}] instead of [{expected_marker}].")
    if expected_marker not in mapping:
        raise MarkerMappingError(f"Marker [{expected_marker}] is not mapped.")
    return mapping[expected_marker]
