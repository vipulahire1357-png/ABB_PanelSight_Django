"""OpenCV-annotated derivative image of a perception result. Never draws verdicts."""
from __future__ import annotations

import cv2
import numpy as np

from .coordinates import to_opencv_corners
from .schemas import ObservationStatus, PerceptionResult

ANNOTATION_VERSION = "annotate.v1"
# RGB colours
COLORS = {
    "device": (103, 100, 246),      # ABB lilac
    "device_id": (255, 0, 15),      # ABB red
    "upper": (0, 160, 80),
    "lower": (0, 120, 220),
    "unassigned": (130, 130, 130),
}
UNCERTAIN = (255, 170, 0)


def _dashed_rect(img, p0, p1, color, thickness, dash=8):
    (x0, y0), (x1, y1) = p0, p1
    for x in range(x0, x1, dash * 2):
        cv2.line(img, (x, y0), (min(x + dash, x1), y0), color, thickness)
        cv2.line(img, (x, y1), (min(x + dash, x1), y1), color, thickness)
    for y in range(y0, y1, dash * 2):
        cv2.line(img, (x0, y), (x0, min(y + dash, y1)), color, thickness)
        cv2.line(img, (x1, y), (x1, min(y + dash, y1)), color, thickness)


def _label(img, text, anchor, color, scale, thickness):
    h, w = img.shape[:2]
    text = "".join(c if c.isascii() and c.isprintable() else "?" for c in text[:64])
    (tw, th), base = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, thickness)
    while len(text) > 1 and tw + 4 > w:
        text = text[:-1]
        (tw, th), base = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, thickness)
    x, y = anchor
    x = max(0, min(x, w - tw - 4))
    y_top = y - th - base - 4
    if y_top < 0:
        y_top = min(h - th - base - 4, y + 2)
    cv2.rectangle(img, (x, y_top), (x + tw + 4, y_top + th + base + 4), color, -1)
    cv2.putText(img, text, (x + 2, y_top + th + 2), cv2.FONT_HERSHEY_SIMPLEX, scale, (255, 255, 255),
                thickness, cv2.LINE_AA)


def annotate(rgb: np.ndarray, result: PerceptionResult) -> np.ndarray:
    """Return an annotated RGB copy. Uncertain observations use dashed boxes and a '?' marker."""
    canvas = np.array(rgb, copy=True)
    h, w = canvas.shape[:2]
    scale = max(0.35, min(1.0, min(w, h) / 900.0))
    th = max(1, int(round(min(w, h) / 500.0)))
    ft = max(1, th - 1 if th > 1 else 1)

    def draw(box, color, text, uncertain):
        p0, p1 = to_opencv_corners(box)
        if uncertain:
            _dashed_rect(canvas, p0, p1, color, th)
            text = text + " ?"
        else:
            cv2.rectangle(canvas, p0, p1, color, th)
        _label(canvas, text, (p0[0], p0[1]), UNCERTAIN if uncertain else color, scale, ft)

    dev = result.device
    if dev and dev.bbox:
        draw(dev.bbox, COLORS["device"], "device", dev.status != ObservationStatus.OK)
    if dev and dev.device_id and dev.device_id.bbox:
        d = dev.device_id
        draw(d.bbox, COLORS["device_id"], f"ID {d.text if d.text is not None else '(unreadable)'}",
             d.status != ObservationStatus.OK and not d.verified)
    for group in ("upper", "lower", "unassigned"):
        for f in getattr(result.ferrules, group):
            if f.bbox is None:
                continue
            text = f"{f.observation_id} {f.text if f.text is not None else '(unreadable)'}"
            draw(f.bbox, COLORS[group], text, f.status != ObservationStatus.OK and not f.verified)
    return canvas


def annotate_png(rgb: np.ndarray, result: PerceptionResult) -> bytes:
    out = annotate(rgb, result)
    ok, buf = cv2.imencode(".png", cv2.cvtColor(out, cv2.COLOR_RGB2BGR))
    if not ok:  # pragma: no cover
        raise RuntimeError("Annotation encoding failed.")
    return buf.tobytes()
