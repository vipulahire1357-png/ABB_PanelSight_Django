"""End-to-end engine behaviour with mocked providers."""
import asyncio
import hashlib
import json

import pytest

from inspection_engine import EngineConfig, InferenceOptions, InspectionEngine, ProcessingStatus
from inspection_engine.exceptions import InputValidationError, ProviderTimeoutError
from inspection_engine.schemas import PerceptionResult
from inspection_engine.testing import primary_response, synthetic_input

from .conftest import marker_of, run


def engine(provider, **cfg):
    return InspectionEngine(EngineConfig(**cfg), provider=provider)


async def inspect(eng, item):
    async with eng:
        return await eng.inspect(item)


def test_complete_result_schema_and_provenance(sample, make_provider):
    item, truth, _ = sample
    p = make_provider(primary_response(truth), usage={"prompt_tokens": 900, "completion_tokens": 120,
                                                      "total_tokens": 1020})
    r = run(inspect(engine(p), item))
    assert r.status == ProcessingStatus.COMPLETE
    assert r.schema_version == "panelsight.perception.v1"
    assert r.acquisition_id == item.acquisition.acquisition_id and r.request_id == item.request_id
    assert r.cropped_sha256 == hashlib.sha256(item.image_bytes).hexdigest()
    assert r.device.bbox == truth.device_box
    assert r.provenance.prompt_version == "primary.v1" and r.provenance.provider == "fake"
    assert r.metrics.input_tokens == 900 and r.metrics.provider_requests == 1
    assert r.metrics.total_ms >= r.metrics.preprocessing_ms
    dumped = json.loads(r.model_dump_json())
    assert "PASS" not in json.dumps(dumped) and "FAIL" not in json.dumps(dumped)
    PerceptionResult.model_validate(dumped)  # round trip
    assert r.to_source_box(r.device.bbox) == (truth.device_box[0] + 100, truth.device_box[1] + 50,
                                              truth.device_box[2] + 100, truth.device_box[3] + 50)


def test_invalid_input_rejected_before_provider(sample, make_provider):
    item, truth, _ = sample
    p = make_provider(primary_response(truth))
    bad = item.model_copy(update={"image_bytes": item.image_bytes[:-1] + b"\x00"})
    with pytest.raises(InputValidationError):
        run(inspect(engine(p), bad))
    assert p.requests == []


def test_provider_not_configured_returns_error_without_key(sample):
    item, _, _ = sample
    r = run(inspect(InspectionEngine(EngineConfig(provider="abby")), item))
    assert r.status == ProcessingStatus.ERROR and r.error.code == "provider_not_configured"
    r = run(inspect(InspectionEngine(EngineConfig()), item))
    assert r.error.code == "provider_not_configured"


@pytest.mark.parametrize("reply,code", [
    ("not json", "response_invalid_json"), ('{"a":1,"a":2}', "response_duplicate_key"),
    ('{"device": null}', "response_missing_field"),
])
def test_malformed_provider_output_is_error(sample, make_provider, reply, code):
    item, _, _ = sample
    r = run(inspect(engine(make_provider(reply)), item))
    assert r.status == ProcessingStatus.ERROR and r.error.code == code


def test_ambiguous_timeout_reported(sample, make_provider):
    item, _, _ = sample
    r = run(inspect(engine(make_provider(lambda req: ProviderTimeoutError("t"))), item))
    assert r.error.code == "provider_timeout" and r.error.ambiguous_outcome and r.error.retryable


def test_original_image_bytes_immutable(sample, make_provider):
    item, truth, rgb = sample
    before = bytes(item.image_bytes)
    p = make_provider(primary_response(truth, statuses={"-BAR1-3": "ambiguous"}),
                      targeted=lambda req: {"marker": marker_of(req), "text": "-BAR1-3",
                                            "legibility": "legible", "status": "ok"})
    eng = engine(p, verification={"enabled": True})

    async def main():
        async with eng:
            r = await eng.inspect(item)
            png = eng.annotate(item, r)
            return r, png
    r, png = run(main())
    assert item.image_bytes == before
    assert hashlib.sha256(item.image_bytes).hexdigest() == item.acquisition.cropped_sha256
    assert png != item.image_bytes and png.startswith(b"\x89PNG")


def test_outbound_resize_coordinates_map_back(make_provider):
    item, truth, _ = synthetic_input(width=1800, height=2200)
    p = make_provider(primary_response(truth))
    opts = InferenceOptions(outbound={"name": "small", "max_long_side": 1100, "format": "jpeg"})
    item = item.model_copy(update={"options": opts})
    r = run(inspect(engine(p), item))
    assert p.requests[0].images[0].mime_type == "image/jpeg"
    assert max(p.requests[0].images[0].width, p.requests[0].images[0].height) == 1100
    assert r.metrics.outbound_height == 1100
    for (name, box), obs in zip(truth.upper, r.ferrules.upper):
        assert all(abs(a - b) <= 3 for a, b in zip(box, obs.bbox))
    assert r.coordinates.provider_transform["outbound_to_crop"]["scale_x"] == pytest.approx(2.0)


def test_cache_hit_and_bypass(sample, make_provider):
    item, truth, _ = sample
    p = make_provider(primary_response(truth))
    eng = engine(p)

    async def main():
        async with eng:
            a = await eng.inspect(item)
            b = await eng.inspect(item)
            c = await eng.inspect(item.model_copy(update={"options": InferenceOptions(cache_bypass=True)}))
            other = item.model_copy(update={"authorization_scope": "user:2"})
            d = await eng.inspect(other)
            e = await eng.inspect(item.model_copy(update={"authorization_scope": None}))
            return a, b, c, d, e
    a, b, c, d, e = run(main())
    assert not a.provenance.cache_hit and b.provenance.cache_hit and not c.provenance.cache_hit
    assert not d.provenance.cache_hit and not e.provenance.cache_hit
    assert len(p.requests) == 4
    assert b.model_dump(exclude={"metrics", "provenance", "created_at"}) == \
        a.model_dump(exclude={"metrics", "provenance", "created_at"})


def test_failures_not_cached(sample, make_provider):
    item, truth, _ = sample
    replies = ["garbage", primary_response(truth)]
    p = make_provider(lambda req: replies.pop(0))
    eng = engine(p)

    async def main():
        async with eng:
            return await eng.inspect(item), await eng.inspect(item)
    a, b = run(main())
    assert a.status == ProcessingStatus.ERROR and b.status == ProcessingStatus.COMPLETE
    assert not b.provenance.cache_hit


def test_batch_order_bounded_and_invalid_items(make_provider):
    items, by_size = [], {}
    for i in range(6):
        item, truth, _ = synthetic_input(device_id=f"BAR{i}", seed=i, width=400 + 10 * i, height=500)
        items.append(item)
        by_size[(truth.width, truth.height)] = truth
    items[2] = items[2].model_copy(update={"image_bytes": b"\x89PNG\r\n\x1a\nxx"})

    def primary(req):  # deterministic association via the image actually sent
        image = req.images[0]
        return primary_response(by_size[(image.width, image.height)])

    p = make_provider(primary, latency_s=0.02)
    eng = engine(p, concurrency={"max_concurrent_images": 2, "max_concurrent_requests": 2})

    async def main():
        async with eng:
            return await eng.inspect_batch(items)
    results = run(main())
    assert [r.acquisition_id for r in results] == [i.acquisition.acquisition_id for i in items]
    assert results[2].status == ProcessingStatus.ERROR and results[2].error.code == "image_hash_mismatch"
    for i, r in enumerate(results):
        if i != 2:
            assert r.device.device_id.text == f"BAR{i}" and r.image.width == 400 + 10 * i
    assert p.max_in_flight <= 2 and len(p.requests) == 5


def test_targeted_verification_disagreement_never_overwrites(sample, make_provider):
    item, truth, _ = sample
    p = make_provider(primary_response(truth, statuses={"-BAR1-15": "ambiguous"}),
                      targeted=lambda req: {"marker": marker_of(req), "text": "-BAR1-16",
                                            "legibility": "legible", "status": "ok"})
    r = run(inspect(engine(p, verification={"enabled": True}), item))
    f = r.ferrules.lower[0]
    assert f.text == "-BAR1-15" and not f.verified  # original preserved
    v = r.verifications[0]
    assert v.observed_text == "-BAR1-16" and v.agreement.value == "disagrees"
    assert v.original_text == "-BAR1-15" and v.target_observation_id == f.observation_id
    assert f.verification_ids == [v.verification_id]
    assert r.status == ProcessingStatus.REVIEW_REQUIRED


def test_targeted_new_reading_requires_review(sample, make_provider):
    item, truth, _ = sample
    p = make_provider(primary_response(truth, texts={"-BAR1-5": None}, statuses={"-BAR1-5": "unreadable"}),
                      targeted=lambda req: {"marker": marker_of(req), "text": "-BAR1-5",
                                            "legibility": "legible", "status": "ok"})
    r = run(inspect(engine(p, verification={"enabled": True}), item))
    assert r.ferrules.upper[2].text is None
    assert r.verifications[0].agreement.value == "new_reading"
    assert r.status == ProcessingStatus.REVIEW_REQUIRED


def test_verification_disabled_by_default(sample, make_provider):
    item, truth, _ = sample
    p = make_provider(primary_response(truth, statuses={"-BAR1-3": "ambiguous"}))
    r = run(inspect(engine(p), item))
    assert r.verifications == [] and len(p.requests) == 1
    eng = engine(p)

    async def main():
        async with eng:
            with pytest.raises(Exception) as e:
                await eng.verify(item, r)
            return e.value.code
    assert run(main()) == "verification_disabled"


def test_verification_wrong_marker_is_failure(sample, make_provider):
    item, truth, _ = sample
    p = make_provider(primary_response(truth, statuses={"-BAR1-3": "ambiguous"}),
                      targeted=lambda req: {"marker": 99, "text": "-BAR1-3", "legibility": "legible", "status": "ok"})
    r = run(inspect(engine(p, verification={"enabled": True}), item))
    assert r.verifications[0].error.code == "marker_mapping_invalid"
    assert r.status == ProcessingStatus.REVIEW_REQUIRED


def test_verification_budget_and_concurrency(sample, make_provider):
    item, truth, _ = sample
    statuses = {n: "ambiguous" for n, _ in truth.upper + truth.lower}
    p = make_provider(primary_response(truth, statuses=statuses),
                      targeted=lambda req: {"marker": marker_of(req), "text": None, "legibility": "illegible",
                                            "status": "unreadable"}, latency_s=0.02)
    eng = engine(p, verification={"enabled": True, "max_requests_per_image": 3},
                 concurrency={"max_concurrent_requests": 2})
    r = run(inspect(eng, item))
    assert len(r.verifications) == 3 and len(p.requests) == 4
    assert any(i.code == "verification_budget_exhausted" for i in r.issues)
    assert p.max_in_flight <= 2
    assert [v.verification_id for v in r.verifications] == ["v001", "v002", "v003"]


def test_explicit_verify_returns_new_result(sample, make_provider):
    item, truth, _ = sample
    p = make_provider(primary_response(truth),
                      targeted=lambda req: {"marker": marker_of(req), "text": "-BAR1-1", "legibility": "legible",
                                            "status": "ok"})
    eng = engine(p, verification={"enabled": True})

    async def main():
        async with eng:
            r = await eng.inspect(item.model_copy(update={"options": InferenceOptions(targeted_verification=False)}))
            v = await eng.verify(item, r, observation_ids=["f001"])
            return r, v
    r, v = run(main())
    assert r.verifications == [] and len(v.verifications) == 1
    assert v.verifications[0].agreement.value == "agrees" and v.verifications[0].set_of_mark
    assert v.status == ProcessingStatus.COMPLETE


def test_set_of_mark_disabled_variant(sample, make_provider):
    item, truth, _ = sample
    p = make_provider(primary_response(truth, statuses={"-BAR1-3": "ambiguous"}),
                      targeted=lambda req: {"marker": marker_of(req), "text": "-BAR1-3",
                                            "legibility": "legible", "status": "ok"})
    r = run(inspect(engine(p, verification={"enabled": True, "use_set_of_mark": False}), item))
    assert not r.verifications[0].set_of_mark and "box [" not in p.requests[1].dynamic_suffix


def test_presence_verification(sample, make_provider):
    from inspection_engine import PresenceRegion
    item, truth, _ = sample
    p = make_provider(None, presence=lambda req: {"marker": 1, "presence": "visibly_absent",
                                                  "region_visibility": "insufficient"})
    eng = engine(p, verification={"enabled": True})
    lower = truth.lower[0][1]
    tiny = (5, 5, 12, 12)  # below the minimum assessable region -> not assessable, no request

    async def main():
        async with eng:
            return await eng.verify_presence(item, [PresenceRegion("slot-1", lower), PresenceRegion("slot-2", tiny)])
    recs = run(main())
    assert recs[0].presence.value == "uncertain" and "absence_downgraded" in recs[0].reason
    assert recs[1].presence.value == "not_assessable" and len(p.requests) == 1


def test_sync_wrapper(sample, make_provider):
    item, truth, _ = sample
    eng = engine(make_provider(primary_response(truth)))
    r = eng.inspect_sync(item)
    assert r.status == ProcessingStatus.COMPLETE

    async def inside():
        with pytest.raises(RuntimeError):
            eng.inspect_sync(item)
    run(inside())


def test_lifecycle_errors(sample, make_provider):
    item, truth, _ = sample
    eng = engine(make_provider(primary_response(truth)))
    with pytest.raises(Exception) as e:
        run(eng.inspect(item))
    assert e.value.code == "engine_closed"


def test_overall_deadline_blocks_queued_requests(sample, make_provider):
    item, truth, _ = sample
    p = make_provider(primary_response(truth), latency_s=0.4)
    eng = engine(p, concurrency={"max_concurrent_requests": 1, "max_concurrent_images": 2})
    slow = item.model_copy(update={"authorization_scope": "user:a"})
    hurried = item.model_copy(update={"authorization_scope": "user:b",
                                      "options": InferenceOptions(deadline_s=0.1)})

    async def main():
        async with eng:
            return await asyncio.gather(eng.inspect(slow), eng.inspect(hurried))
    a, b = run(main())
    assert a.status == ProcessingStatus.COMPLETE
    assert b.status == ProcessingStatus.ERROR and b.error.code == "deadline_exceeded"
    assert len(p.requests) == 1


def test_annotation_rejects_foreign_result(sample, make_provider):
    item, truth, _ = sample
    eng = engine(make_provider(primary_response(truth)))
    r = eng.inspect_sync(item)
    other, _, _ = synthetic_input(seed=5)
    with pytest.raises(InputValidationError):
        eng.annotate(other, r)


def test_engine_cancellation_releases_resources(sample, make_provider):
    item, truth, _ = sample
    p = make_provider(primary_response(truth), latency_s=1.0)
    eng = engine(p, concurrency={"max_concurrent_requests": 1, "max_concurrent_images": 1})

    async def main():
        async with eng:
            task = asyncio.create_task(eng.inspect(item))
            await asyncio.sleep(0.3)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            p.latency_s = 0.0
            fresh = item.model_copy(update={"options": InferenceOptions(cache_bypass=True)})
            return await asyncio.wait_for(eng.inspect(fresh), 5.0)
    r = run(main())
    assert r.status == ProcessingStatus.COMPLETE
    assert eng.scheduler.in_flight == 0
