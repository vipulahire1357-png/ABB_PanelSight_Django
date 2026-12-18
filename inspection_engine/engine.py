"""The single Common Inspection Engine shared by Golden Reference generation and inspection.

Perception only. The engine never decides PASS or FAIL.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Callable, Sequence, Type

import httpx
from pydantic import BaseModel

from .annotation import annotate_png
from .cache import CachedEntry, InferenceCache, MemoryInferenceCache, cache_key
from .config import EngineConfig
from .contracts import EngineInput, ValidatedImage, validate_engine_input
from .exceptions import (
    ConfigError,
    DeadlineExceededError,
    EngineClosedError,
    EngineError,
    InputValidationError,
    ProviderNotConfiguredError,
)
from .metrics import ProcessingMetrics, Stopwatch
from .orchestration import InferenceScheduler, RequestBudget
from .preprocessing import prepare_outbound
from .presence import PresenceRegion
from .prompts import (
    PRIMARY_PROMPT_VERSION,
    PRIMARY_STATIC,
    SYSTEM_PROMPT,
    primary_dynamic,
    prompt_sha256,
)
from .provider_schemas import PRIMARY_SCHEMA_VERSION, ProviderPrimary, primary_json_schema
from .providers.base import InferenceProvider, ProviderImage, ProviderRequest
from .redaction import redact
from .schemas import (
    ENGINE_VERSION,
    CoordinateInfo,
    ErrorInfo,
    ImageInfo,
    PerceptionResult,
    ProcessingStatus,
    Provenance,
    VerificationRecord,
)
from .validation import (
    ConversionContext,
    compute_status,
    convert_primary,
    parse_strict_json,
    validate_provider,
)
from .verification import Verifier


@dataclass
class CallOutcome:
    parsed: BaseModel
    payload: dict[str, Any]
    from_cache: bool
    flags: list[str]
    model_reported: str | None


class InspectionEngine:
    """Public engine facade.

    Lifecycle::

        engine = InspectionEngine(config)
        await engine.start()
        try:
            result = await engine.inspect(engine_input)
        finally:
            await engine.aclose()

    or ``async with InspectionEngine(config) as engine: ...``. One instance (and therefore one
    provider client, one concurrency limit and one cache) should be shared per event loop/process.
    """

    def __init__(self, config: EngineConfig | None = None, *, provider: InferenceProvider | None = None,
                 cache: InferenceCache | None = None, transport: httpx.AsyncBaseTransport | None = None,
                 sleep: Callable[[float], Any] | None = None):
        self.config = config or EngineConfig()
        self._provider = provider
        self._transport = transport
        self._provider_error: EngineError | None = None
        self._owns_cache = cache is None
        self.cache: InferenceCache | None = cache if cache is not None else (
            MemoryInferenceCache(self.config.cache) if self.config.cache.enabled else None)
        self._sleep = sleep
        self._scheduler: InferenceScheduler | None = None
        self._verifier = Verifier(self)
        self._started = False
        self._closed = False
        self._image_slots: asyncio.Semaphore | None = None
        self._verification_slots: asyncio.Semaphore | None = None

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> "InspectionEngine":
        if self._closed:
            raise EngineClosedError("Engine has been closed.")
        if self._started:
            return self
        if self._provider is None:
            self._provider = self._build_provider()
        if self._provider is not None:
            await self._provider.start()
            self._scheduler = InferenceScheduler(self._provider, self.config.concurrency, sleep=self._sleep)
        self._image_slots = asyncio.Semaphore(self.config.concurrency.max_concurrent_images)
        self._verification_slots = asyncio.Semaphore(self.config.concurrency.max_concurrent_requests)
        self._started = True
        return self

    async def aclose(self) -> None:
        if self._provider is not None:
            await self._provider.aclose()
        if self._owns_cache and isinstance(self.cache, MemoryInferenceCache):
            self.cache.clear()
        self._started = False
        self._closed = True

    async def __aenter__(self) -> "InspectionEngine":
        return await self.start()

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    def _build_provider(self) -> InferenceProvider | None:
        if self.config.provider == "none":
            self._provider_error = ProviderNotConfiguredError(
                "No inference provider configured (PANELSIGHT_INFERENCE_PROVIDER).")
            return None
        if self.config.provider == "abby":
            from .providers.abby import AbbyProvider
            try:
                return AbbyProvider(self.config.abby, transport=self._transport)
            except ConfigError as exc:
                self._provider_error = ProviderNotConfiguredError(str(exc))
                return None
        self._provider_error = ProviderNotConfiguredError("Unsupported provider.")  # pragma: no cover
        return None

    @property
    def provider(self) -> InferenceProvider | None:
        return self._provider

    @property
    def scheduler(self) -> InferenceScheduler | None:
        return self._scheduler

    def _require_started(self) -> None:
        if self._closed:
            raise EngineClosedError("Engine has been closed.")
        if not self._started:
            raise EngineClosedError("Engine is not started. Use 'await engine.start()' or 'async with'.")

    @asynccontextmanager
    async def image_slot(self, budget):
        """Share the full-resolution image limit across all public operations."""
        try:
            await asyncio.wait_for(self._image_slots.acquire(), timeout=max(0, budget.time_left()))
        except asyncio.TimeoutError:
            raise DeadlineExceededError("Deadline exceeded waiting for an image slot.") from None
        try:
            yield
        finally:
            self._image_slots.release()

    @asynccontextmanager
    async def verification_slot(self, budget):
        """Bound the number of prepared verification images held in memory."""
        try:
            await asyncio.wait_for(self._verification_slots.acquire(), timeout=max(0, budget.time_left()))
        except asyncio.TimeoutError:
            raise DeadlineExceededError("Deadline exceeded waiting for a verification slot.") from None
        try:
            yield
        finally:
            self._verification_slots.release()

    # ------------------------------------------------------------------ helpers
    def provider_identity(self, prompt_version: str, prompt_hash: str, schema_version: str) -> dict[str, Any]:
        p = self._provider
        config = self.config.abby.model_dump(mode="json")
        config["api_key"] = hashlib.sha256(
            self.config.abby.api_key.get_secret_value().encode()
        ).hexdigest() if self.config.abby.api_key else None
        fingerprint = hashlib.sha256(json.dumps(config, sort_keys=True, default=str).encode()).hexdigest()
        return {"provider": getattr(p, "name", "none"), "model": getattr(p, "model", None),
                "provider_config_sha256": fingerprint,
                "response_format": getattr(p, "response_format_mode", None),
                "box_convention": p.box_convention.model_dump() if p else None,
                "prompt_version": prompt_version, "prompt_sha256": prompt_hash,
                "provider_schema": schema_version, "engine_version": ENGINE_VERSION}

    async def cached_call(self, request: ProviderRequest, *, key: str | None, budget: RequestBudget,
                          metrics: ProcessingMetrics, use_cache: bool, cache_bypass: bool,
                          model: Type[BaseModel],
                          validate_payload: Callable[[Any], Any] | None = None) -> CallOutcome:
        caching = self.cache is not None and use_cache and key is not None
        if caching and not cache_bypass:
            entry = self.cache.get(key)  # type: ignore[union-attr]
            if entry is not None:
                try:
                    parsed = model.model_validate(entry.payload)
                    if validate_payload:
                        validate_payload(parsed)
                except Exception:
                    parsed = None
                if parsed is not None:
                    metrics.cache_hits += 1
                    return CallOutcome(parsed, entry.payload, True, [], entry.model_reported)
            metrics.cache_misses += 1
        if self._scheduler is None:
            raise self._provider_error or ProviderNotConfiguredError("Provider not available.")
        response = await self._scheduler.call(request, budget=budget, metrics=metrics,
                                              dedup_key=(key + (":bypass" if cache_bypass else "")) if key else None)
        sw = Stopwatch()
        data, flags = parse_strict_json(response.text)
        parsed = validate_provider(model, data)
        if validate_payload:
            validate_payload(parsed)
        metrics.validation_ms = round(metrics.validation_ms + sw.ms(), 3)
        if caching:
            self.cache.set(key, CachedEntry(payload=data, model_reported=response.model_reported))  # type: ignore[union-attr]
        return CallOutcome(parsed, data, False, flags, response.model_reported)

    def _base_result(self, item: EngineInput, **kwargs: Any) -> dict[str, Any]:
        acq = item.acquisition
        return dict(
            request_id=item.request_id, acquisition_id=acq.acquisition_id,
            source_sha256=acq.source.source_sha256, normalized_sha256=acq.source.normalized_sha256,
            cropped_image_id=acq.cropped_image_id, cropped_sha256=acq.cropped_sha256,
            image=ImageInfo(width=acq.crop_dimensions.width, height=acq.crop_dimensions.height,
                            crop_offset_x=acq.crop.x, crop_offset_y=acq.crop.y,
                            normalized_width=acq.source.normalized_dimensions.width,
                            normalized_height=acq.source.normalized_dimensions.height),
            **kwargs)

    def _provenance(self, item: EngineInput, *, cache_hit: bool = False, model_reported: str | None = None,
                    outbound: dict[str, Any] | None = None) -> Provenance:
        p = self._provider
        return Provenance(provider=getattr(p, "name", self.config.provider), model=getattr(p, "model", None),
                          model_reported=model_reported, endpoint_host=getattr(p, "endpoint_host", None),
                          prompt_version=PRIMARY_PROMPT_VERSION, prompt_sha256=prompt_sha256(SYSTEM_PROMPT, PRIMARY_STATIC),
                          provider_schema_version=PRIMARY_SCHEMA_VERSION,
                          response_format_mode=getattr(p, "response_format_mode", None),
                          outbound_profile=outbound, purpose=item.options.purpose, cache_hit=cache_hit)

    def _error_result(self, item: EngineInput, exc: BaseException, metrics: ProcessingMetrics,
                      outbound: dict[str, Any] | None = None, model_reported: str | None = None) -> PerceptionResult:
        secrets = self._provider.secrets() if self._provider else []
        if isinstance(exc, EngineError):
            err = ErrorInfo(code=exc.code, message=redact(str(exc), secrets, max_len=500),
                            retryable=exc.retryable, ambiguous_outcome=exc.ambiguous_outcome)
        else:
            err = ErrorInfo(code="internal_error", message=redact(f"{type(exc).__name__}", secrets))
        return PerceptionResult(**self._base_result(item), status=ProcessingStatus.ERROR, error=err,
                                provenance=self._provenance(item, outbound=outbound, model_reported=model_reported),
                                metrics=metrics)

    def _validate(self, item: EngineInput) -> ValidatedImage:
        if not isinstance(item, EngineInput):
            raise InputValidationError("Expected EngineInput.", code="input_invalid")
        return validate_engine_input(item, self.config.limits)

    # ------------------------------------------------------------------ public API
    async def inspect(self, item: EngineInput, *, budget: RequestBudget | None = None) -> PerceptionResult:
        """Primary perception (plus optional targeted verification) for one validated crop.

        Raises ``InputValidationError`` for invalid or tampered input before any provider request.
        Provider, deadline, budget and response-validation failures return ``status="error"``.
        """
        self._require_started()
        if not isinstance(item, EngineInput):
            raise InputValidationError("Expected EngineInput.", code="input_invalid")
        total = Stopwatch()
        opts, cfg = item.options, self.config
        # The overall deadline starts now and also covers waiting for an image slot.
        if budget is None:
            budget = RequestBudget(
                min(opts.max_requests or cfg.concurrency.max_requests_per_image,
                    cfg.concurrency.max_requests_per_image),
                min(opts.deadline_s or cfg.concurrency.operation_deadline_s,
                    cfg.concurrency.operation_deadline_s),
            )
        slots = self._image_slots
        try:
            await asyncio.wait_for(slots.acquire(), timeout=max(0.01, budget.time_left()))  # type: ignore[union-attr]
        except asyncio.TimeoutError:
            return self._error_result(item, DeadlineExceededError("Deadline exceeded waiting for an image slot."),
                                      ProcessingMetrics())
        try:
            # The image slot bounds how many full-resolution crops are decoded and held at once.
            return await self._inspect_locked(item, budget, total)
        finally:
            slots.release()  # type: ignore[union-attr]

    async def _inspect_locked(self, item: EngineInput, budget: RequestBudget,
                              total: Stopwatch) -> PerceptionResult:
        # CPU-bound decode/hash/encode run in a worker thread so the event loop stays responsive.
        image = await asyncio.to_thread(self._validate, item)
        metrics = ProcessingMetrics()
        cfg = self.config
        opts = item.options
        profile = opts.outbound or cfg.outbound
        sw = Stopwatch()
        outbound = await asyncio.to_thread(prepare_outbound, image.rgb, profile)
        metrics.preprocessing_ms = sw.ms()
        metrics.outbound_width, metrics.outbound_height = outbound.width, outbound.height
        outbound_info = {**profile.model_dump(), "width": outbound.width, "height": outbound.height,
                         "sha256": outbound.sha256, "bytes": len(outbound.data)}
        if self._provider is None:
            metrics.total_ms = total.ms()
            return self._error_result(item, self._provider_error or ProviderNotConfiguredError(), metrics,
                                      outbound_info)
        request = ProviderRequest(
            operation="primary", system=SYSTEM_PROMPT, static_prefix=PRIMARY_STATIC,
            dynamic_suffix=primary_dynamic(outbound.width, outbound.height),
            images=(ProviderImage(outbound.data, outbound.mime_type, outbound.width, outbound.height,
                                  outbound.filename),),
            json_schema=primary_json_schema(), schema_name="panelsight_primary",
            max_output_tokens=cfg.abby.max_output_tokens)
        key = cache_key(scope=item.authorization_scope, operation="primary", components={
            "crop_sha256": image.sha256, "image_sha256": outbound.sha256, "outbound": profile.model_dump(),
            **self.provider_identity(PRIMARY_PROMPT_VERSION, prompt_sha256(SYSTEM_PROMPT, PRIMARY_STATIC),
                                     PRIMARY_SCHEMA_VERSION)})
        try:
            call = await self.cached_call(request, key=key, budget=budget, metrics=metrics,
                                          use_cache=opts.use_cache, cache_bypass=opts.cache_bypass,
                                          model=ProviderPrimary)
            ctx = ConversionContext(self._provider.box_convention, outbound.transform, image.width,
                                    image.height, cfg.geometry)
            sw = Stopwatch()
            parts = convert_primary(call.parsed, ctx, call.flags)  # type: ignore[arg-type]
            metrics.validation_ms = round(metrics.validation_ms + sw.ms(), 3)
        except asyncio.CancelledError:
            raise
        except EngineError as exc:
            metrics.total_ms = total.ms()
            return self._error_result(item, exc, metrics, outbound_info)
        result = PerceptionResult(
            **self._base_result(item),
            coordinates=CoordinateInfo(provider_transform={
                "provider_box_convention": self._provider.box_convention.model_dump(),
                "outbound_to_crop": outbound.transform.model_dump(mode="json")}),
            status=compute_status(parts.device, parts.ferrules, parts.issues),
            device=parts.device, ferrules=parts.ferrules, rows=parts.rows, issues=parts.issues,
            provenance=self._provenance(item, cache_hit=call.from_cache, model_reported=call.model_reported,
                                        outbound=outbound_info),
            metrics=metrics)
        verify = cfg.verification.enabled and opts.targeted_verification is not False
        max_v = opts.verification_max_requests if opts.verification_max_requests is not None \
            else cfg.verification.max_requests_per_image
        max_v = min(max_v, cfg.verification.max_requests_per_image)
        if verify and max_v > 0:
            result = await self._verifier.run_ocr(image.rgb, result, scope=item.authorization_scope,
                                                  budget=budget, max_requests=max_v, metrics=metrics,
                                                  use_cache=opts.use_cache, cache_bypass=opts.cache_bypass)
        metrics.total_ms = total.ms()
        result.metrics = metrics
        return result

    async def verify(self, item: EngineInput, result: PerceptionResult, *, observation_ids: list[str] | None = None,
                     max_requests: int | None = None) -> PerceptionResult:
        """Targeted OCR verification on an existing result. Returns a new result; the input is unchanged.

        Paid verification must be explicitly enabled in configuration (``verification.enabled``).
        """
        self._require_started()
        if not self.config.verification.enabled:
            raise ConfigError("Targeted verification is disabled (PANELSIGHT_TARGETED_VERIFICATION_ENABLED).",
                              code="verification_disabled")
        metrics = ProcessingMetrics()
        total = Stopwatch()
        max_v = min(max_requests if max_requests is not None else self.config.verification.max_requests_per_image,
                    self.config.verification.max_requests_per_image)
        if max_v < 0:
            raise ConfigError("Verification request limit must be non-negative.")
        budget = RequestBudget(max_v, item.options.deadline_s or self.config.concurrency.operation_deadline_s)
        async with self.image_slot(budget):
            image = await asyncio.to_thread(self._validate, item)
            self._check_result_identity(item, result)
            out = await self._verifier.run_ocr(
                image.rgb, result, scope=item.authorization_scope, budget=budget,
                max_requests=max_v, metrics=metrics, use_cache=item.options.use_cache,
                cache_bypass=item.options.cache_bypass, explicit=observation_ids,
            )
        metrics.total_ms = total.ms()
        merged = out.metrics.model_copy(deep=True)
        merged.merge(metrics)
        out.metrics = merged
        return out

    async def verify_presence(self, item: EngineInput, regions: Sequence[PresenceRegion], *,
                              max_requests: int | None = None) -> list[VerificationRecord]:
        """Physical-presence verification of caller-supplied crop regions (future decision engine)."""
        self._require_started()
        if not self.config.verification.enabled:
            raise ConfigError("Targeted verification is disabled (PANELSIGHT_TARGETED_VERIFICATION_ENABLED).",
                              code="verification_disabled")
        max_v = min(max_requests if max_requests is not None else self.config.verification.max_requests_per_image,
                    self.config.verification.max_requests_per_image)
        if max_v < 0:
            raise ConfigError("Verification request limit must be non-negative.")
        if len(regions) > self.config.geometry.max_ferrules:
            raise InputValidationError("Too many presence regions.", code="too_many_regions")
        budget = RequestBudget(max(1, max_v), item.options.deadline_s or self.config.concurrency.operation_deadline_s)
        async with self.image_slot(budget):
            image = await asyncio.to_thread(self._validate, item)
            return await self._verifier.run_presence(
                image.rgb, None, list(regions), scope=item.authorization_scope,
                cropped_sha256=image.sha256, budget=budget, max_requests=max_v,
                metrics=ProcessingMetrics(), use_cache=item.options.use_cache,
                cache_bypass=item.options.cache_bypass,
            )

    async def inspect_batch(self, items: Sequence[EngineInput]) -> list[PerceptionResult]:
        """Inspect independent images with bounded concurrency. Output order equals input order.

        A fixed pool of ``max_concurrent_images`` workers is used, so at most that many full-resolution
        images are decoded at once. Invalid inputs yield ``status="error"`` results instead of raising.
        """
        self._require_started()
        results: list[PerceptionResult | None] = [None] * len(items)
        queue: asyncio.Queue[int] = asyncio.Queue()
        for i in range(len(items)):
            queue.put_nowait(i)

        async def worker() -> None:
            while True:
                try:
                    i = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                item = items[i]
                try:
                    results[i] = await self.inspect(item)
                except InputValidationError as exc:
                    results[i] = self._invalid_input_result(item, exc)

        workers = [asyncio.create_task(worker())
                   for _ in range(min(self.config.concurrency.max_concurrent_images, max(1, len(items))))]
        try:
            await asyncio.gather(*workers)
        except BaseException:
            for w in workers:
                w.cancel()
            raise
        return [r for r in results if r is not None]

    def _invalid_input_result(self, item: EngineInput, exc: InputValidationError) -> PerceptionResult:
        metrics = ProcessingMetrics()
        try:
            return self._error_result(item, exc, metrics)
        except Exception:  # metadata itself unusable
            raise exc

    def inspect_sync(self, item: EngineInput) -> PerceptionResult:
        """Blocking wrapper for scripts and management commands. Manages its own lifecycle.

        Must not be called from a running event loop or on an engine already started elsewhere.
        """
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            raise RuntimeError("inspect_sync cannot run inside an event loop; use 'await engine.inspect()'.")
        if self._started:
            raise RuntimeError("inspect_sync requires an engine that is not already started.")

        async def run() -> PerceptionResult:
            await self.start()
            try:
                return await self.inspect(item)
            finally:
                await self.aclose()
                self._closed = False  # allow another synchronous call

        return asyncio.run(run())

    def annotate(self, item: EngineInput, result: PerceptionResult) -> bytes:
        """Annotated PNG derivative. The original crop bytes are never modified."""
        image = self._validate(item)
        self._check_result_identity(item, result)
        return annotate_png(image.rgb, result)

    @staticmethod
    def _check_result_identity(item: EngineInput, result: PerceptionResult) -> None:
        acq = item.acquisition
        if (result.request_id != item.request_id or result.acquisition_id != acq.acquisition_id
                or result.cropped_image_id != acq.cropped_image_id
                or result.cropped_sha256 != acq.cropped_sha256
                or result.source_sha256 != acq.source.source_sha256
                or result.normalized_sha256 != acq.source.normalized_sha256
                or (result.image.width, result.image.height, result.image.crop_offset_x, result.image.crop_offset_y)
                != (acq.crop.width, acq.crop.height, acq.crop.x, acq.crop.y)):
            raise InputValidationError("Result does not belong to this acquisition.", code="result_image_mismatch")


__all__ = ["InspectionEngine", "CallOutcome"]
