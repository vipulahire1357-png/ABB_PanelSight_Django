"""Targeted verification and presence workflows on top of a primary result.

Original observations are preserved unchanged. Each verification produces a separate
``VerificationRecord`` with provenance and an explicit agreement value. Only an exact,
legible, independent re-reading that agrees with the primary text resolves OCR uncertainty;
disagreements and new readings always require human review.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from .cache import cache_key
from .exceptions import (
    BudgetExceededError,
    DeadlineExceededError,
    EngineError,
    GeometryError,
    ProviderError,
)
from .metrics import ProcessingMetrics
from .orchestration import RequestBudget
from .presence import PresenceRegion, assess_region, interpret_presence, prepare_presence
from .prompts import (
    PRESENCE_PROMPT_VERSION,
    PRESENCE_STATIC,
    SYSTEM_PROMPT,
    TARGETED_OCR_PROMPT_VERSION,
    TARGETED_OCR_STATIC,
    prompt_sha256,
)
from .provider_schemas import (
    PRESENCE_SCHEMA_VERSION,
    TARGETED_OCR_SCHEMA_VERSION,
    ProviderPresence,
    ProviderTargetedOCR,
)
from .schemas import (
    Agreement,
    ErrorInfo,
    ObservationStatus,
    PerceptionResult,
    PresenceState,
    VerificationRecord,
)
from .set_of_mark import OVERLAY_VERSION, validate_response_marker
from .targeted_ocr import (
    RESOLVABLE_ISSUES,
    Target,
    agreement,
    confirms,
    prepare_target,
    select_targets,
)
from .validation import clean_text, compute_status, make_issue

if TYPE_CHECKING:  # pragma: no cover
    from .engine import InspectionEngine

_STATUS = {"ok": ObservationStatus.OK, "unreadable": ObservationStatus.UNREADABLE,
           "ambiguous": ObservationStatus.AMBIGUOUS, "occluded": ObservationStatus.OCCLUDED,
           "partially_visible": ObservationStatus.PARTIALLY_VISIBLE}


def _error(exc: BaseException) -> ErrorInfo:
    if isinstance(exc, EngineError):
        return ErrorInfo(code=exc.code, message=str(exc)[:300], retryable=exc.retryable,
                         ambiguous_outcome=exc.ambiguous_outcome)
    return ErrorInfo(code="internal_error", message=type(exc).__name__)


@dataclass
class _Outcome:
    record: VerificationRecord
    confirmed: bool


class Verifier:
    def __init__(self, engine: "InspectionEngine"):
        self.engine = engine

    async def run_ocr(self, rgb: np.ndarray, result: PerceptionResult, *, scope: str | None, budget: RequestBudget,
                      max_requests: int, metrics: ProcessingMetrics, use_cache: bool, cache_bypass: bool,
                      explicit: list[str] | None = None) -> PerceptionResult:
        result = result.model_copy(deep=True)
        targets = select_targets(result, explicit)
        start_index = len(result.verifications)
        runnable: list[Target] = []
        for t in targets:
            if t.bbox is None:
                result.issues.append(make_issue("verification_not_possible", t.observation_id))
            else:
                runnable.append(t)
        if len(runnable) > max_requests:
            result.issues.append(make_issue("verification_budget_exhausted",
                                            detail=f"{len(runnable) - max_requests} target(s) skipped"))
            runnable = runnable[:max_requests]
        if not runnable:
            result.status = compute_status(result.device, result.ferrules, result.issues)
            return result
        op_budget = budget.sub_budget(max_requests)
        tasks = [self._verify_one(rgb, result, t, i, scope=scope, budget=op_budget, metrics=metrics,
                                  use_cache=use_cache, cache_bypass=cache_bypass)
                 for i, t in enumerate(runnable, start=start_index + 1)]
        outcomes = await asyncio.gather(*tasks)  # concurrency bounded by the shared scheduler
        for t, outcome in zip(runnable, outcomes):  # deterministic association by target order
            rec = outcome.record
            result.verifications.append(rec)
            obs = result.observation(t.observation_id)
            if obs is not None:
                obs.verification_ids.append(rec.verification_id)
            if rec.error is not None:
                result.issues.append(make_issue("verification_failed", t.observation_id, detail=rec.error.code))
                continue
            if rec.agreement == Agreement.AGREES and outcome.confirmed:
                result.issues.append(make_issue("verification_confirmed", t.observation_id))
                if obs is not None and obs.status in (ObservationStatus.AMBIGUOUS, ObservationStatus.OCCLUDED,
                                                      ObservationStatus.PARTIALLY_VISIBLE) \
                        and "status_text_contradiction" not in obs.flags:
                    obs.verified = True
                    for issue in result.issues:
                        if issue.observation_id == t.observation_id and issue.code in RESOLVABLE_ISSUES \
                                and issue.resolved_by is None:
                            issue.resolved_by = rec.verification_id
            elif rec.agreement == Agreement.DISAGREES:
                result.issues.append(make_issue("verification_disagreement", t.observation_id,
                                                detail=f"{rec.verification_id}"))
            elif rec.agreement == Agreement.NEW_READING:
                result.issues.append(make_issue("verification_new_reading", t.observation_id,
                                                detail=f"{rec.verification_id}"))
            elif rec.agreement in (Agreement.VERIFICATION_UNREADABLE, Agreement.BOTH_UNREADABLE):
                result.issues.append(make_issue("verification_unreadable", t.observation_id))
        result.status = compute_status(result.device, result.ferrules, result.issues)
        return result

    async def _verify_one(self, rgb, result: PerceptionResult, target: Target, index: int, *, scope, budget,
                          metrics, use_cache, cache_bypass) -> _Outcome:
        try:
            async with self.engine.verification_slot(budget):
                return await self._verify_one_locked(
                    rgb, result, target, index, scope=scope, budget=budget, metrics=metrics,
                    use_cache=use_cache, cache_bypass=cache_bypass,
                )
        except DeadlineExceededError as exc:
            return _Outcome(VerificationRecord(
                verification_id=f"v{index:03d}", kind="ocr", target_observation_id=target.observation_id,
                reason=target.reason, prompt_version=TARGETED_OCR_PROMPT_VERSION, error=_error(exc),
            ), False)

    async def _verify_one_locked(self, rgb, result: PerceptionResult, target: Target, index: int, *,
                                 scope, budget, metrics, use_cache, cache_bypass) -> _Outcome:
        eng = self.engine
        cfg = eng.config
        obs = result.observation(target.observation_id)
        base = dict(verification_id=f"v{index:03d}", kind="ocr", target_observation_id=target.observation_id,
                    reason=target.reason, original_text=getattr(obs, "text", None),
                    original_status=getattr(obs, "status", None), prompt_version=TARGETED_OCR_PROMPT_VERSION)
        try:
            prepared = await asyncio.to_thread(
                prepare_target, rgb, result, target, cfg.verification,
                cfg.outbound.model_copy(update={"max_long_side": None}), cfg.abby.verify_max_output_tokens,
            )
        except (GeometryError, EngineError) as exc:
            return _Outcome(VerificationRecord(**base, error=_error(exc)), False)
        base.update(marker=prepared.marker, set_of_mark=prepared.set_of_mark, roi_bbox=prepared.roi_bbox)
        key = cache_key(scope=scope, operation="targeted_ocr", components={
            "crop_sha256": result.cropped_sha256, "image_sha256": prepared.image.sha256,
            "marker": prepared.marker, "roi": list(prepared.roi_bbox), "set_of_mark": prepared.set_of_mark,
            "overlay": OVERLAY_VERSION, **eng.provider_identity(TARGETED_OCR_PROMPT_VERSION,
                                                               prompt_sha256(SYSTEM_PROMPT, TARGETED_OCR_STATIC),
                                                               TARGETED_OCR_SCHEMA_VERSION)})
        try:
            call = await eng.cached_call(prepared.request, key=key, budget=budget, metrics=metrics,
                                         use_cache=use_cache, cache_bypass=cache_bypass, model=ProviderTargetedOCR,
                                         validate_payload=lambda p: validate_response_marker(
                                             prepared.marker, p.marker, {prepared.marker: target.observation_id}))
            parsed, from_cache = call.parsed, call.from_cache
            validate_response_marker(prepared.marker, parsed.marker, {prepared.marker: target.observation_id})
        except asyncio.CancelledError:
            raise
        except (ProviderError, EngineError, BudgetExceededError, DeadlineExceededError) as exc:
            return _Outcome(VerificationRecord(**base, error=_error(exc)), False)
        text, _flags = clean_text(parsed.text)
        agree = agreement(getattr(obs, "text", None), text)
        record = VerificationRecord(**base, observed_text=text, observed_status=_STATUS[parsed.status],
                                    legibility=parsed.legibility, agreement=agree, from_cache=from_cache)
        return _Outcome(record, confirms(parsed, agree))

    async def run_presence(self, rgb: np.ndarray, result: PerceptionResult | None, regions: list[PresenceRegion], *,
                           scope: str | None, cropped_sha256: str, budget: RequestBudget, max_requests: int,
                           metrics: ProcessingMetrics, use_cache: bool, cache_bypass: bool) -> list[VerificationRecord]:
        eng = self.engine
        cfg = eng.config
        records: list[VerificationRecord | None] = [None] * len(regions)
        jobs = []
        op_budget = budget.sub_budget(max_requests)
        for i, region in enumerate(regions):
            base = dict(verification_id=f"p{i + 1:03d}", kind="presence", target_observation_id=region.region_id,
                        reason=region.reason, prompt_version=PRESENCE_PROMPT_VERSION, roi_bbox=None, marker=1,
                        set_of_mark=True)
            try:
                assessment = await asyncio.to_thread(assess_region, rgb, region.bbox, cfg.verification)
            except GeometryError as exc:
                records[i] = VerificationRecord(**base, presence=PresenceState.NOT_ASSESSABLE, error=_error(exc))
                continue
            if not assessment.assessable:
                records[i] = VerificationRecord(**{**base, "reason": f"{region.reason}:{assessment.reason}"},
                                                presence=PresenceState.NOT_ASSESSABLE)
                continue
            if len(jobs) >= max_requests:
                records[i] = VerificationRecord(**{**base, "reason": f"{region.reason}:budget_exhausted"},
                                                presence=PresenceState.NOT_ASSESSABLE)
                continue
            jobs.append((i, region, assessment, base))

        async def one_locked(i, region, assessment, base):
            try:
                request, roi, image = await asyncio.to_thread(
                    prepare_presence, rgb, region, cfg.verification,
                    cfg.outbound.model_copy(update={"max_long_side": None}), cfg.abby.verify_max_output_tokens,
                )
            except EngineError as exc:
                return i, VerificationRecord(**base, presence=PresenceState.NOT_ASSESSABLE, error=_error(exc))
            base = {**base, "roi_bbox": roi}
            key = cache_key(scope=scope, operation="presence", components={
                "crop_sha256": cropped_sha256, "image_sha256": image.sha256, "region": list(region.bbox),
                "overlay": OVERLAY_VERSION, **eng.provider_identity(PRESENCE_PROMPT_VERSION,
                                                                   prompt_sha256(SYSTEM_PROMPT, PRESENCE_STATIC),
                                                                   PRESENCE_SCHEMA_VERSION)})
            try:
                call = await eng.cached_call(request, key=key, budget=op_budget, metrics=metrics,
                                             use_cache=use_cache, cache_bypass=cache_bypass, model=ProviderPresence,
                                             validate_payload=lambda p: validate_response_marker(
                                                 1, p.marker, {1: region.region_id}))
                parsed, from_cache = call.parsed, call.from_cache
                validate_response_marker(1, parsed.marker, {1: region.region_id})
            except asyncio.CancelledError:
                raise
            except EngineError as exc:
                return i, VerificationRecord(**base, presence=PresenceState.UNCERTAIN, error=_error(exc))
            state, flags = interpret_presence(parsed, assessment)
            reason = base["reason"] + (":" + ",".join(flags) if flags else "")
            return i, VerificationRecord(**{**base, "reason": reason}, presence=state, from_cache=from_cache)

        async def one(i, region, assessment, base):
            try:
                async with eng.verification_slot(op_budget):
                    return await one_locked(i, region, assessment, base)
            except DeadlineExceededError as exc:
                return i, VerificationRecord(**base, presence=PresenceState.UNCERTAIN, error=_error(exc))

        for i, rec in await asyncio.gather(*(one(*job) for job in jobs)):
            records[i] = rec
        return [r for r in records if r is not None]


__all__ = ["Verifier", "PresenceRegion"]
