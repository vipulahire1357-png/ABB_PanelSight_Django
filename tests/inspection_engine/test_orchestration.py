"""Scheduler: retries, backoff, rate limits, deadlines, budgets, cancellation, dedup, concurrency."""
import asyncio

import pytest

from inspection_engine.config import ConcurrencyConfig
from inspection_engine.exceptions import (
    BudgetExceededError,
    DeadlineExceededError,
    ProviderAuthError,
    ProviderConnectError,
    ProviderRateLimitError,
    ProviderServerError,
    ProviderTimeoutError,
)
from inspection_engine.metrics import ProcessingMetrics
from inspection_engine.orchestration import InferenceScheduler, RequestBudget
from inspection_engine.providers.base import ProviderRequest
from inspection_engine.providers.fake import FakeProvider

from .conftest import run

REQ = ProviderRequest("primary", "s", "p", "d", (), None, "x", 10)


def cfg(**kw):
    base = dict(max_concurrent_requests=2, max_retries=2, backoff_base_s=0.001, backoff_max_s=0.01)
    base.update(kw)
    return ConcurrencyConfig(**base)


def scripted(outcomes, latency=0.0):
    seq = list(outcomes)

    def responder(_):
        item = seq.pop(0) if len(seq) > 1 else seq[0]
        return item
    return FakeProvider(responder, latency_s=latency)


def budget(n=10, t=5.0):
    return RequestBudget(n, t)


def test_retry_then_success():
    p = scripted([ProviderConnectError("x"), ProviderRateLimitError("rl", retry_after=0.001), {"ok": 1}])
    s = InferenceScheduler(p, cfg())
    m = ProcessingMetrics()
    resp = run(s.call(REQ, budget=budget(), metrics=m))
    assert resp.text == '{"ok": 1}'
    assert m.provider_attempts == 3 and m.provider_retries == 2 and m.provider_requests == 1


def test_retries_bounded():
    p = scripted([ProviderConnectError("x")])
    s = InferenceScheduler(p, cfg(max_retries=2))
    with pytest.raises(ProviderConnectError) as e:
        run(s.call(REQ, budget=budget(), metrics=ProcessingMetrics()))
    assert e.value.attempts == 3 and len(p.requests) == 3


def test_non_retryable_not_retried():
    p = scripted([ProviderAuthError("no")])
    s = InferenceScheduler(p, cfg())
    with pytest.raises(ProviderAuthError):
        run(s.call(REQ, budget=budget(), metrics=ProcessingMetrics()))
    assert len(p.requests) == 1


def test_ambiguous_outcome_not_retried_by_default():
    for exc in (ProviderTimeoutError("t"), ProviderServerError("5xx")):
        p = scripted([exc, {"ok": 1}])
        s = InferenceScheduler(p, cfg())
        with pytest.raises(type(exc)) as e:
            run(s.call(REQ, budget=budget(), metrics=ProcessingMetrics()))
        assert e.value.ambiguous_outcome and len(p.requests) == 1
    p = scripted([ProviderTimeoutError("t"), {"ok": 1}])
    s = InferenceScheduler(p, cfg(retry_ambiguous=True))
    assert run(s.call(REQ, budget=budget(), metrics=ProcessingMetrics())).text == '{"ok": 1}'


def test_budget_limits_attempts():
    p = scripted([ProviderConnectError("x")])
    s = InferenceScheduler(p, cfg(max_retries=5))
    with pytest.raises(ProviderConnectError):
        run(s.call(REQ, budget=budget(n=2), metrics=ProcessingMetrics()))
    assert len(p.requests) == 2
    with pytest.raises(BudgetExceededError):
        run(s.call(REQ, budget=RequestBudget(0, 5), metrics=ProcessingMetrics()))


def test_deadline_exceeded_while_queued():
    p = FakeProvider(lambda r: {"ok": 1}, latency_s=0.3)
    s = InferenceScheduler(p, cfg(max_concurrent_requests=1))

    async def main():
        b1 = RequestBudget(5, 5.0)
        b2 = RequestBudget(5, 0.1)
        first = asyncio.create_task(s.call(REQ, budget=b1, metrics=ProcessingMetrics()))
        await asyncio.sleep(0.01)
        with pytest.raises(DeadlineExceededError):
            await s.call(REQ, budget=b2, metrics=ProcessingMetrics())
        await first
    run(main())


def test_rate_limit_cooldown_is_shared():
    calls = []

    async def responder(_):
        loop = asyncio.get_running_loop()
        calls.append(loop.time())
        if len(calls) == 1:
            return ProviderRateLimitError("rl", retry_after=0.25)
        return {"ok": 1}

    p = FakeProvider(responder)
    s = InferenceScheduler(p, cfg(max_concurrent_requests=4))

    async def main():
        a = asyncio.create_task(s.call(REQ, budget=budget(), metrics=ProcessingMetrics()))
        await asyncio.sleep(0.05)  # B arrives during A's cooldown
        b = asyncio.create_task(s.call(REQ, budget=budget(), metrics=ProcessingMetrics()))
        await asyncio.gather(a, b)
    run(main())
    assert len(calls) == 3
    # every call after the 429 respects the shared cooldown
    assert min(calls[1:]) - calls[0] >= 0.24


def test_concurrency_limit_shared():
    p = FakeProvider(lambda r: {"ok": 1}, latency_s=0.05)
    s = InferenceScheduler(p, cfg(max_concurrent_requests=3))

    async def main():
        await asyncio.gather(*(s.call(REQ, budget=budget(), metrics=ProcessingMetrics()) for _ in range(12)))
    run(main())
    assert p.max_in_flight == 3 and s.max_in_flight == 3


def test_in_flight_deduplication():
    p = FakeProvider(lambda r: {"ok": 1}, latency_s=0.05)
    s = InferenceScheduler(p, cfg())

    async def main():
        metrics = [ProcessingMetrics() for _ in range(5)]
        out = await asyncio.gather(*(s.call(REQ, budget=budget(), metrics=m, dedup_key="k") for m in metrics))
        return out, metrics
    out, metrics = run(main())
    assert len(p.requests) == 1 and all(o.text == out[0].text for o in out)
    assert sum(m.deduplicated_requests for m in metrics) == 4


def test_cancellation_releases_slot_and_abandons_work():
    p = FakeProvider(lambda r: {"ok": 1}, latency_s=0.5)
    s = InferenceScheduler(p, cfg(max_concurrent_requests=1))

    async def main():
        task = asyncio.create_task(s.call(REQ, budget=budget(), metrics=ProcessingMetrics(), dedup_key="c"))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0)
        assert s.in_flight == 0
        p.latency_s = 0.0
        resp = await asyncio.wait_for(s.call(REQ, budget=budget(), metrics=ProcessingMetrics()), 1.0)
        return resp
    assert run(main()).text == '{"ok": 1}'


def test_backoff_has_jitter_and_bounds():
    import random
    s = InferenceScheduler(FakeProvider(lambda r: {}), cfg(backoff_base_s=1, backoff_max_s=8), rng=random.Random(1))
    delays = [s.backoff(i, None) for i in range(6)]
    assert all(0 < d <= 8 for d in delays) and delays[0] >= 1
    assert s.backoff(0, 3.0) == 3.0
