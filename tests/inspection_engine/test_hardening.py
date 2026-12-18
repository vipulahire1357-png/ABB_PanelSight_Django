
import httpx
import pytest
from pydantic import ValidationError

from inspection_engine import EngineConfig, InferenceOptions, InspectionEngine
from inspection_engine.config import AbbyConfig, config_from_panelsight
from inspection_engine.exceptions import (
    ConfigError,
    InputValidationError,
    ProviderResponseError,
    ProviderTimeoutError,
    ResponseValidationError,
)
from inspection_engine.metrics import ProcessingMetrics
from inspection_engine.orchestration import InferenceScheduler, RequestBudget
from inspection_engine.providers.abby import AbbyProvider
from inspection_engine.providers.base import ProviderRequest
from inspection_engine.providers.fake import FakeProvider
from inspection_engine.testing import primary_response, synthetic_input
from inspection_engine.validation import parse_strict_json

from .conftest import run


@pytest.mark.parametrize("url", [
    "http://api.abby.abb.com", "https://example.com", "https://api.abby.abb.com.evil.test",
    "https://api.abby.abb.com@evil.test", "https://api.abby.abb.com:444",
    "https://api.abby.abb.com/path", "https://api.abby.abb.com?redirect=evil",
])
def test_only_approved_gateway_is_allowed(url):
    with pytest.raises(ValidationError):
        AbbyConfig(base_url=url)


@pytest.mark.parametrize("options", [
    {"chat_path": "/../other"}, {"chat_path": "/api?redirect=1"}, {"verify_tls": False},
    {"reasoning_effort": "minimal"}, {"response_format": "json_schema"},
    {"image_part_style": "openai_image_url"}, {"temperature": 0.0},
    {"auth_header": "Host"}, {"auth_scheme": "Bearer\r\nX-Header"},
])
def test_unsafe_or_unconfirmed_configuration_is_rejected(options):
    with pytest.raises(ValidationError):
        AbbyConfig(**options)


def test_capability_confirmation_and_auth_scheme_mapping():
    config = config_from_panelsight({
        "PANELSIGHT_ABBY_CONFIRMED_CAPABILITIES": "reasoning_effort,json_schema",
        "PANELSIGHT_ABBY_REASONING_EFFORT": "minimal",
        "PANELSIGHT_ABBY_RESPONSE_FORMAT": "json_schema",
        "PANELSIGHT_ABBY_AUTH_SCHEME": "none",
    })
    assert config.abby.reasoning_effort == "minimal"
    assert config.abby.auth_scheme == ""
    assert config.abby.response_format == "json_schema"
    with pytest.raises(ConfigError):
        config_from_panelsight({"PANELSIGHT_ABBY_REASONING_EFFORT": "minimal"})


def test_response_stream_is_bounded_and_redirects_are_not_followed():
    class Stream(httpx.AsyncByteStream):
        def __init__(self):
            self.read = 0

        async def __aiter__(self):
            for _ in range(10):
                self.read += 1
                yield b"x" * 1025

    stream = Stream()
    calls = []

    def handler(request):
        calls.append(request.url)
        return httpx.Response(200, stream=stream)

    request = ProviderRequest("primary", "system", "prefix", "", (), None, "test", 100)

    async def main():
        provider = AbbyProvider(AbbyConfig(api_key="test-key-123", max_response_bytes=1024),
                                transport=httpx.MockTransport(handler))
        await provider.start()
        try:
            with pytest.raises(ProviderResponseError, match="size limit"):
                await provider.send(request, timeout_s=5)
        finally:
            await provider.aclose()
        redirect = AbbyProvider(AbbyConfig(api_key="test-key-123"), transport=httpx.MockTransport(
            lambda req: (calls.append(req.url) or httpx.Response(
                307, headers={"Location": "https://example.com"}, content=b""))))
        await redirect.start()
        try:
            from inspection_engine.exceptions import ProviderRequestError
            with pytest.raises(ProviderRequestError):
                await redirect.send(request, timeout_s=5)
        finally:
            await redirect.aclose()

    run(main())
    assert stream.read == 1
    assert len(calls) == 2 and all(url.host == "api.abby.abb.com" for url in calls)


def test_deadline_cancels_uncooperative_provider():
    provider = FakeProvider(lambda _: {}, latency_s=1)
    scheduler = InferenceScheduler(provider, EngineConfig().concurrency)
    request = ProviderRequest("primary", "", "", "", (), None, "test", 100)

    async def main():
        with pytest.raises(ProviderTimeoutError):
            await scheduler.call(request, budget=RequestBudget(1, 0.15), metrics=ProcessingMetrics())
        assert provider.in_flight == scheduler.in_flight == 0

    run(main())


def test_request_options_cannot_enable_unapproved_verification():
    item, truth, _ = synthetic_input(options=InferenceOptions(targeted_verification=True))
    provider = FakeProvider(lambda _: primary_response(truth, statuses={"-BAR1-3": "ambiguous"}))
    result = InspectionEngine(EngineConfig(), provider=provider).inspect_sync(item)
    assert not result.verifications
    assert len(provider.requests) == 1


def test_annotation_rejects_different_acquisition_identity():
    item, truth, _ = synthetic_input()
    engine = InspectionEngine(EngineConfig(), provider=FakeProvider(lambda _: primary_response(truth)))
    result = engine.inspect_sync(item)
    changed = result.model_copy(update={"acquisition_id": "another-acquisition"})
    with pytest.raises(InputValidationError) as exc:
        engine.annotate(item, changed)
    assert exc.value.code == "result_image_mismatch"


def test_owned_cache_is_cleared_when_engine_closes():
    item, truth, _ = synthetic_input()
    provider = FakeProvider(lambda _: primary_response(truth))
    engine = InspectionEngine(EngineConfig(), provider=provider)

    async def main():
        async with engine:
            await engine.inspect(item)
            assert len(engine.cache) == 1
        assert len(engine.cache) == 0

    run(main())


@pytest.mark.parametrize("text", ['{"x":1e999}', '{"x":' + "9" * 100 + '}'])
def test_numeric_overflow_rejected(text):
    with pytest.raises(ResponseValidationError):
        parse_strict_json(text)
