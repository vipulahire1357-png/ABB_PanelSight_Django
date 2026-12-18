"""Physical-presence verification for regions supplied by a future decision engine.

Perception non-detection is never treated as confirmed absence. ``visibly_absent`` is
accepted only when the model reports sufficient visibility AND deterministic local quality
checks pass; otherwise the result is downgraded to ``uncertain`` or ``not_assessable``
with explicit flags.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

import numpy as np

from .config import OutboundProfile, VerificationConfig
from .coordinates import Box, expand_box, to_pixel_box, validate_pixel_box
from .preprocessing import OutboundImage, encode, extract_region, region_quality, scale_roi
from .prompts import PRESENCE_PROMPT_VERSION, PRESENCE_STATIC, SYSTEM_PROMPT, presence_dynamic
from .provider_schemas import ProviderPresence, presence_json_schema
from .providers.base import ProviderImage, ProviderRequest
from .schemas import PresenceState
from .set_of_mark import MarkTarget, render


@dataclass(frozen=True)
class PresenceRegion:
    region_id: str
    bbox: Box  # canonical crop frame
    reason: str = "presence_check"


@dataclass(frozen=True)
class RegionAssessment:
    assessable: bool
    reason: str | None
    quality: dict[str, float]


def assess_region(rgb: np.ndarray, bbox: Box, cfg: VerificationConfig) -> RegionAssessment:
    h, w = rgb.shape[:2]
    validate_pixel_box(list(bbox), w, h)
    x0, y0, x1, y1 = bbox
    if min(x1 - x0, y1 - y0) < cfg.presence_min_region_px:
        return RegionAssessment(False, "region_too_small", {})
    q = region_quality(rgb, bbox)
    if q["black_fraction"] > 0.85:
        return RegionAssessment(False, "region_too_dark", q)
    if q["saturated_fraction"] > 0.85:
        return RegionAssessment(False, "region_overexposed", q)
    if q["laplacian_variance"] < cfg.presence_blur_threshold:
        return RegionAssessment(False, "region_blurred_or_featureless", q)
    return RegionAssessment(True, None, q)


def prepare_presence(rgb: np.ndarray, region: PresenceRegion, cfg: VerificationConfig, profile: OutboundProfile,
                     max_output_tokens: int) -> tuple[ProviderRequest, Box, OutboundImage]:
    h, w = rgb.shape[:2]
    roi = expand_box(region.bbox, cfg.roi_context_ratio, cfg.roi_min_context_px, w, h)
    arr, transform = extract_region(rgb, roi)
    arr, transform = scale_roi(arr, transform, cfg.roi_min_short_side, cfg.roi_max_long_side)
    rh, rw = arr.shape[:2]
    local = to_pixel_box(transform.from_crop(region.bbox), rw, rh)
    overlay = render(arr, [MarkTarget(1, region.region_id, local)])
    data, mime = encode(overlay.rgb, profile)
    image = OutboundImage(data, mime, rw, rh, transform, hashlib.sha256(data).hexdigest(), profile.name)
    request = ProviderRequest(operation="presence", system=SYSTEM_PROMPT, static_prefix=PRESENCE_STATIC,
                              dynamic_suffix=presence_dynamic(1),
                              images=(ProviderImage(data, mime, rw, rh, image.filename),),
                              json_schema=presence_json_schema(), schema_name="presence",
                              max_output_tokens=max_output_tokens)
    return request, roi, image


def interpret_presence(parsed: ProviderPresence, assessment: RegionAssessment) -> tuple[PresenceState, list[str]]:
    flags: list[str] = []
    state = PresenceState(parsed.presence)
    if state == PresenceState.VISIBLY_ABSENT and parsed.region_visibility != "sufficient":
        flags.append("absence_downgraded_insufficient_visibility")
        state = PresenceState.UNCERTAIN
    if state == PresenceState.VISIBLY_ABSENT and not assessment.assessable:
        flags.append("absence_downgraded_quality_gate")
        state = PresenceState.UNCERTAIN
    return state, flags


__all__ = ["PresenceRegion", "RegionAssessment", "assess_region", "prepare_presence", "interpret_presence",
           "PRESENCE_PROMPT_VERSION"]
