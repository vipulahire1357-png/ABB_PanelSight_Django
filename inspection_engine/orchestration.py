"""Bounded asynchronous scheduling of provider requests (Technique 5).

``InferenceScheduler`` is the only layer that retries. It owns:
* one shared concurrency limit across primary, verification and batch paths;
* a shared rate-limit cooldown honoured by all queued requests;
* bounded retries with exponential backoff and jitter;
* per-image/per-operation request budgets and overall deadlines;
* process-local de-duplication of identical in-flight requests;
* cancellation that releases slots and abandons orphaned work.

Process-local de-duplication is NOT durable idempotency. A request whose outcome is
ambiguous (timeout after send, 5xx, broken connection) is not retried unless explicitly
configured, and the error is marked ``ambiguous_outcome`` so the host application can
reconcile using its own durable request identity.
"""
from __future__ import annotations

import asyncio
import random
import time
from typing import Awaitable, Callable

from .config import ConcurrencyConfig
from .exceptions import (
    BudgetExceededError,
    DeadlineExceededError,
    ProviderError,
    ProviderTimeoutError,
)
from .metrics import ProcessingMetrics
from .providers.base import InferenceProvider, ProviderRequest, ProviderResponse


class RequestBudget:
    """Paid-request and time budget for one image/operation. Every attempt consumes one unit."""

    def __init__(self, max_requests: int, deadline_s: float, *, clock: Callable[[], float] = time.monotonic):
        self.max_requests = max_requests
        self.used = 0
        self._clock = clock
        self.deadline = clock() + deadline_s

    @property
    def remaining(self) -> int:
        return self.max_requests - self.used

    def time_left(self) -> float:
        return self.deadline - self._clock()

    def consume(self) -> None:
        if self.used >= self.max_requests:
            raise BudgetExceededError("Request budget exhausted.")
        self.used += 1

    def sub_budget(self, max_requests: int) -> "RequestBudget":
        """A child budget sharing this deadline and drawing from the parent's remaining units."""
        parent = self

        class _Child(RequestBudget):
            def consume(self_inner) -> None:  # noqa: N805
                if self_inner.used >= self_inner.max_requests:
                    raise BudgetExceededError("Operation budget exhausted.")
                parent.consume()
                self_inner.used += 1

        child = _Child.__new__(_Child)
        child.max_requests = min(max_requests, self.remaining)
        child.used = 0
        child._clock = self._clock
        child.deadline = self.deadline
        return child


class InferenceScheduler:
    def __init__(self, provider: InferenceProvider, config: ConcurrencyConfig, *,
                 sleep: Callable[[float], Awaitable[None]] | None = None,
                 rng: random.Random | None = None, clock: Callable[[], float] = time.monotonic):
        self.provider = provider
        self.config = config
        self._sleep = sleep or asyncio.sleep
        self._rng = rng or random.Random()
        self._clock = clock
        self._sem: asyncio.Semaphore | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._cooldown_until = 0.0
        self._inflight: dict[str, list] = {}
        self.in_flight = 0
        self.max_in_flight = 0
        self.total_attempts = 0

    def _semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._sem is None or self._loop is not loop:
            self._sem = asyncio.Semaphore(self.config.max_concurrent_requests)
            self._loop = loop
            self._inflight = {}
        return self._sem

    def backoff(self, retries: int, retry_after: float | None) -> float:
        if retry_after is not None:
            return min(self.config.max_retry_after_s, max(0.0, retry_after))
        base = min(self.config.backoff_max_s, self.config.backoff_base_s * (2 ** retries))
        return min(self.config.backoff_max_s, base + self._rng.uniform(0, base * 0.5))

    async def call(self, request: ProviderRequest, *, budget: RequestBudget, metrics: ProcessingMetrics,
                   dedup_key: str | None = None) -> ProviderResponse:
        if dedup_key is None:
            return await self._run(request, budget, metrics)
        self._semaphore()
        entry = self._inflight.get(dedup_key)
        if entry is None:
            task = asyncio.ensure_future(self._run(request, budget, metrics))
            entry = [task, 0]
            self._inflight[dedup_key] = entry

            def _cleanup(_t, key=dedup_key, ref=entry):
                if self._inflight.get(key) is ref:
                    del self._inflight[key]
            task.add_done_callback(_cleanup)
        else:
            metrics.deduplicated_requests += 1
        entry[1] += 1
        try:
            if budget.time_left() <= 0:
                raise DeadlineExceededError("Operation deadline exceeded.")
            try:
                return await asyncio.wait_for(asyncio.shield(entry[0]), timeout=budget.time_left())
            except asyncio.TimeoutError:
                raise ProviderTimeoutError("Deadline exceeded while sharing a provider request.") from None
        finally:
            entry[1] -= 1
            if entry[1] == 0 and not entry[0].done():
                entry[0].cancel()
                await asyncio.gather(entry[0], return_exceptions=True)

    async def _run(self, request: ProviderRequest, budget: RequestBudget,
                   metrics: ProcessingMetrics) -> ProviderResponse:
        sem = self._semaphore()
        retries = 0
        attempts = 0
        metrics.provider_requests += 1
        while True:
            left = budget.time_left()
            if left <= 0.05:
                raise DeadlineExceededError("Operation deadline exceeded before provider request.")
            cooldown = self._cooldown_until - self._clock()
            if cooldown > 0:
                if cooldown >= left:
                    raise DeadlineExceededError("Rate-limit cooldown exceeds the remaining deadline.")
                await self._sleep(cooldown)
            queued = time.perf_counter()
            try:
                await asyncio.wait_for(sem.acquire(), timeout=max(0.01, budget.time_left()))
            except asyncio.TimeoutError:
                raise DeadlineExceededError("Operation deadline exceeded while queued.") from None
            metrics.queue_wait_ms = round(metrics.queue_wait_ms + (time.perf_counter() - queued) * 1000, 3)
            # A rate limit may have arrived while this request was queued.
            if self._cooldown_until > self._clock():
                sem.release()
                continue
            try:
                budget.consume()
                left = budget.time_left()
                if left <= 0.05:
                    raise DeadlineExceededError("Operation deadline exceeded while queued.")
                attempts += 1
                self.total_attempts += 1
                metrics.provider_attempts += 1
                self.in_flight += 1
                self.max_in_flight = max(self.max_in_flight, self.in_flight)
                try:
                    try:
                        response = await asyncio.wait_for(
                            self.provider.send(request, timeout_s=left), timeout=left
                        )
                    except asyncio.TimeoutError:
                        raise ProviderTimeoutError("Provider deadline exceeded; outcome unknown.") from None
                finally:
                    self.in_flight -= 1
            except ProviderError as exc:
                error = exc
            else:
                metrics.add_usage(response.usage)
                metrics.request_bytes += response.request_bytes
                metrics.image_bytes_sent += response.image_bytes
                metrics.provider_latency_ms = round(metrics.provider_latency_ms + response.latency_s * 1000, 3)
                return response
            finally:
                sem.release()

            error.attempts = attempts
            if error.retry_after is not None or error.code == "provider_rate_limited":
                delay = self.backoff(retries, error.retry_after)
                self._cooldown_until = max(self._cooldown_until, self._clock() + delay)
            if not error.retryable or retries >= self.config.max_retries:
                raise error
            if error.ambiguous_outcome and not self.config.retry_ambiguous:
                raise error
            if budget.remaining <= 0:
                raise error
            delay = self.backoff(retries, error.retry_after)
            if delay >= budget.time_left():
                raise error
            retries += 1
            metrics.provider_retries += 1
            await self._sleep(delay)
