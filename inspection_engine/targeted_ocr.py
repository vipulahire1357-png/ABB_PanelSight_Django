"""Targeted OCR request construction and response interpretation (Set-of-Mark aware).

Golden Reference values are never accepted by these functions; prompts contain only the
marker number. Verification readings are recorded as separate evidence and never overwrite
the primary observation.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import OutboundProfile, VerificationConfig
from .coordinates import Box, expand_box, intersection, iou, to_pixel_box
from .exceptions import GeometryError
from .preprocessing import OutboundImage, encode, extract_region, scale_roi
from .prompts import (
    SYSTEM_PROMPT,
    TARGETED_OCR_PROMPT_VERSION,
    TARGETED_OCR_STATIC,
    targeted_ocr_dynamic,
)
from .provider_schemas import (
    TARGETED_OCR_SCHEMA_VERSION,
    ProviderTargetedOCR,
    targeted_ocr_json_schema,
)
from .providers.base import ProviderImage, ProviderRequest
from .schemas import Agreement, ObservationStatus, PerceptionResult
from .set_of_mark import MarkTarget, assign_markers, render

UNCERTAIN_STATUSES = {ObservationStatus.UNREADABLE, ObservationStatus.AMBIGUOUS, ObservationStatus.OCCLUDED,
                      ObservationStatus.PARTIALLY_VISIBLE}
UNCERTAIN_FLAGS = ("status_text_contradiction", "suspected_duplicate", "row_conflict", "text_non_ascii",
                   "duplicate_text_in_row", "ferrule_overlaps_device_id")
RESOLVABLE_ISSUES = {"text_ambiguous", "text_occluded", "text_partially_visible"}


@dataclass(frozen=True)
class Target:
    observation_id: str
    reason: str
    bbox: Box | None


@dataclass(frozen=True)
class PreparedTarget:
    target: Target
    marker: int
    roi_bbox: Box
    image: OutboundImage
    request: ProviderRequest
    set_of_mark: bool
    overlay_flags: tuple[str, ...]


def select_targets(result: PerceptionResult, explicit: list[str] | None = None) -> list[Target]:
    """Deterministic target selection, device ID first then ferrules in identifier order."""
    observations = []
    if result.device and result.device.device_id and result.device.device_id.status != ObservationStatus.NOT_FOUND:
        observations.append(result.device.device_id)
    observations.extend(sorted(result.ferrules.all(), key=lambda f: f.observation_id))
    targets: list[Target] = []
    for obs in observations:
        if explicit is not None:
            if obs.observation_id in explicit:
                targets.append(Target(obs.observation_id, "requested", obs.bbox))
            continue
        reason = None
        if obs.status in UNCERTAIN_STATUSES and not obs.verified:
            reason = obs.status.value
        else:
            reason = next((f for f in UNCERTAIN_FLAGS if f in obs.flags), None)
        if reason:
            targets.append(Target(obs.observation_id, reason, obs.bbox))
    return targets


def marker_table(result: PerceptionResult) -> dict[str, int]:
    ids = [f.observation_id for f in result.ferrules.all() if f.bbox is not None]
    if result.device and result.device.device_id and result.device.device_id.bbox is not None:
        ids.append(result.device.device_id.observation_id)
    return {oid: marker for marker, oid in assign_markers(ids).items()}


def _boxes(result: PerceptionResult) -> dict[str, Box]:
    out = {f.observation_id: f.bbox for f in result.ferrules.all() if f.bbox is not None}
    if result.device and result.device.device_id and result.device.device_id.bbox is not None:
        out[result.device.device_id.observation_id] = result.device.device_id.bbox
    return out


def prepare_target(rgb: np.ndarray, result: PerceptionResult, target: Target, cfg: VerificationConfig,
                   profile: OutboundProfile, max_output_tokens: int) -> PreparedTarget:
    if target.bbox is None:
        raise GeometryError("Target has no bounding box.", code="verification_not_possible")
    h, w = rgb.shape[:2]
    markers = marker_table(result)
    marker = markers[target.observation_id]
    roi = expand_box(target.bbox, cfg.roi_context_ratio, cfg.roi_min_context_px, w, h)
    region, transform = extract_region(rgb, roi)
    region, transform = scale_roi(region, transform, cfg.roi_min_short_side, cfg.roi_max_long_side)
    rh, rw = region.shape[:2]
    flags: list[str] = []
    use_som = cfg.use_set_of_mark
    if use_som:
        marks: list[MarkTarget] = []
        boxes = _boxes(result)
        target_local = to_pixel_box(transform.from_crop(target.bbox), rw, rh)
        marks.append(MarkTarget(marker, target.observation_id, target_local))
        for oid, box in sorted(boxes.items()):
            if oid == target.observation_id or intersection(box, roi) <= 0:
                continue
            try:
                local = to_pixel_box(transform.from_crop(box), rw, rh)
            except GeometryError:
                continue
            if iou(local, target_local) > 0.5 or any(iou(local, m.box) > 0.5 for m in marks):
                flags.append(f"neighbour_{oid}_not_marked_overlap")
                continue
            marks.append(MarkTarget(markers[oid], oid, local))
        overlay = render(region, marks)
        region = overlay.rgb
        flags.extend(overlay.flags)
    data, mime = encode(region, profile)
    import hashlib
    image = OutboundImage(data, mime, rw, rh, transform, hashlib.sha256(data).hexdigest(), profile.name)
    request = ProviderRequest(
        operation="targeted_ocr", system=SYSTEM_PROMPT, static_prefix=TARGETED_OCR_STATIC,
        dynamic_suffix=targeted_ocr_dynamic(marker, use_som),
        images=(ProviderImage(data, mime, rw, rh, image.filename),),
        json_schema=targeted_ocr_json_schema(), schema_name="targeted_ocr", max_output_tokens=max_output_tokens)
    return PreparedTarget(target, marker, roi, image, request, use_som, tuple(flags))


def agreement(primary: str | None, observed: str | None) -> Agreement:
    if primary is None and observed is None:
        return Agreement.BOTH_UNREADABLE
    if primary is None:
        return Agreement.NEW_READING
    if observed is None:
        return Agreement.VERIFICATION_UNREADABLE
    return Agreement.AGREES if primary == observed else Agreement.DISAGREES


def confirms(parsed: ProviderTargetedOCR, agreement_value: Agreement) -> bool:
    return agreement_value == Agreement.AGREES and parsed.legibility == "legible" and parsed.status == "ok"


__all__ = ["Target", "PreparedTarget", "select_targets", "prepare_target", "agreement", "confirms",
           "marker_table", "TARGETED_OCR_PROMPT_VERSION", "TARGETED_OCR_SCHEMA_VERSION", "RESOLVABLE_ISSUES"]
