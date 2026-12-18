"""ABBY adapter: payload construction, auth, HTTP classification, envelopes, usage, redaction."""
import json

import httpx
import pytest

from inspection_engine.config import AbbyConfig
from inspection_engine.exceptions import (
    ConfigError,
    ProviderAuthError,
    ProviderCapabilityError,
    ProviderConnectError,
    ProviderRateLimitError,
    ProviderRefusalError,
    ProviderRequestError,
    ProviderResponseError,
    ProviderServerError,
    ProviderTimeoutError,
    ProviderTruncatedError,
)
from inspection_engine.providers.abby import AbbyProvider, parse_retry_after
from inspection_engine.providers.base import ProviderImage, ProviderRequest

from .conftest import run

KEY = "sk-test-SECRET-123456789"


def req(schema=None):
    return ProviderRequest(operation="primary", system="SYS", static_prefix="STATIC", dynamic_suffix="DYN",
                           images=(ProviderImage(b"\x89PNGdata", "image/png", 10, 10, "image.png"),),
                           json_schema=schema or {"type": "object"}, schema_name="s", max_output_tokens=100)


def ok_body(content='{"a": 1}', finish="stop", usage=None, **extra):
    body = {"model": "gemini-3.8-flash", "choices": [{"message": {"content": content}, "finish_reason": finish}]}
    if usage is not None:
        body["usage"] = usage
    body.update(extra)
    return body


def provider(handler, **cfg):
    config = AbbyConfig(api_key=KEY, **cfg)
    return AbbyProvider(config, transport=httpx.MockTransport(handler))


async def send(p, request=None, timeout=5.0):
    await p.start()
    try:
        return await p.send(request or req(), timeout_s=timeout)
    finally:
        await p.aclose()


def test_no_key_never_required_at_import_but_required_for_provider():
    with pytest.raises(ConfigError):
        AbbyProvider(AbbyConfig())
    with pytest.raises(ConfigError):
        AbbyProvider(AbbyConfig(api_key="changeme"))


def test_https_required():
    with pytest.raises(Exception):
        AbbyConfig(base_url="http://api.abby.abb.com")


def test_payload_and_headers():
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("Authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=ok_body(usage={"prompt_tokens": 1200, "completion_tokens": 50,
                                                        "total_tokens": 1250,
                                                        "prompt_tokens_details": {"cached_tokens": 1000}}))

    resp = run(send(provider(handler)))
    assert seen["url"] == "https://api.abby.abb.com/api/v1/chat/completions"
    assert seen["auth"] == f"Bearer {KEY}"
    body = seen["body"]
    assert body["model"] == "gemini-3.8-flash"
    assert body["response_format"] == {"type": "json_object"}
    assert "reasoning_effort" not in body  # never sent speculatively
    assert body["messages"][0] == {"role": "system", "content": "SYS"}
    content = body["messages"][1]["content"]
    assert [c["type"] for c in content] == ["text", "text", "file"]  # static first, dynamic, then image
    assert content[0]["text"] == "STATIC" and content[1]["text"] == "DYN"
    assert content[2]["mime_type"] == "image/png" and not content[2]["url"].startswith("data:")
    assert resp.usage.input_tokens == 1200 and resp.usage.cached_input_tokens == 1000
    assert resp.model_reported == "gemini-3.8-flash"
    assert resp.request_bytes > 0 and resp.image_bytes == len(b"\x89PNGdata")


def test_custom_auth_header_scheme_and_options():
    seen = {}

    def handler(request):
        seen["h"] = request.headers.get("X-Api-Key")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=ok_body())

    run(send(provider(handler, auth_header="X-Api-Key", auth_scheme="", response_format="json_schema",
                      reasoning_effort="minimal", image_part_style="openai_image_url",
                      confirmed_capabilities={"json_schema", "reasoning_effort", "openai_image_url"})))
    assert seen["h"] == KEY
    assert seen["body"]["response_format"]["type"] == "json_schema"
    assert seen["body"]["response_format"]["json_schema"]["strict"] is True
    assert seen["body"]["reasoning_effort"] == "minimal"
    assert seen["body"]["messages"][1]["content"][2]["image_url"]["url"].startswith("data:image/png;base64,")


def test_prompt_only_mode_sends_no_response_format():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=ok_body())

    run(send(provider(handler, response_format="none")))
    assert "response_format" not in seen["body"]


@pytest.mark.parametrize("status,exc,retryable,ambiguous", [
    (401, ProviderAuthError, False, False), (403, ProviderAuthError, False, False),
    (429, ProviderRateLimitError, True, False), (500, ProviderServerError, True, True),
    (503, ProviderServerError, True, True), (501, ProviderRequestError, False, False),
    (404, ProviderRequestError, False, False), (400, ProviderRequestError, False, False),
])
def test_http_error_classification(status, exc, retryable, ambiguous):
    p = provider(lambda r: httpx.Response(status, json={"error": {"message": f"boom {KEY}"}}))
    with pytest.raises(exc) as e:
        run(send(p))
    assert e.value.retryable is retryable and e.value.ambiguous_outcome is ambiguous
    assert KEY not in str(e.value)


def test_capability_rejection_is_explicit():
    p = provider(lambda r: httpx.Response(400, json={"error": {"message": "response_format json_schema unsupported"}}))
    with pytest.raises(ProviderCapabilityError):
        run(send(p))


def test_retry_after_parsed():
    p = provider(lambda r: httpx.Response(429, headers={"Retry-After": "7"}, json={}))
    with pytest.raises(ProviderRateLimitError) as e:
        run(send(p))
    assert e.value.retry_after == 7.0
    assert parse_retry_after("bogus") is None
    assert parse_retry_after("100000") == 600.0


@pytest.mark.parametrize("body,exc", [
    (ok_body(finish="length"), ProviderTruncatedError),
    (ok_body(finish="content_filter"), ProviderRefusalError),
    ({"choices": [{"message": {"content": None, "refusal": "I cannot"}, "finish_reason": "stop"}]}, ProviderRefusalError),
    (ok_body(content="   "), ProviderResponseError),
    ({"error": {"message": "x"}}, ProviderResponseError),
    ([1, 2], ProviderResponseError),
])
def test_envelope_errors(body, exc):
    with pytest.raises(exc):
        run(send(provider(lambda r: httpx.Response(200, json=body))))


def test_non_json_body():
    with pytest.raises(ProviderResponseError):
        run(send(provider(lambda r: httpx.Response(200, text="<html>"))))


def test_content_parts_list_joined():
    body = {"choices": [{"message": {"content": [{"type": "text", "text": "{\"a\""}, {"type": "text", "text": ": 1}"}]},
                         "finish_reason": "stop"}]}
    assert run(send(provider(lambda r: httpx.Response(200, json=body)))).text == '{"a": 1}'


def test_timeouts_are_classified_by_ambiguity():
    def read_timeout(request):
        raise httpx.ReadTimeout("slow", request=request)

    def connect_timeout(request):
        raise httpx.ConnectTimeout("no route", request=request)

    def connect_error(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(ProviderTimeoutError) as e:
        run(send(provider(read_timeout)))
    assert e.value.ambiguous_outcome
    with pytest.raises(ProviderConnectError) as e:
        run(send(provider(connect_timeout)))
    assert not e.value.ambiguous_outcome and e.value.retryable
    with pytest.raises(ProviderConnectError):
        run(send(provider(connect_error)))


def test_ca_bundle_missing_is_config_error(tmp_path):
    cfg = AbbyConfig(api_key=KEY, ca_bundle=tmp_path / "missing.pem")
    with pytest.raises(ConfigError):
        cfg.tls_verify()


def test_engine_end_to_end_through_abby_http_with_rate_limit_retry():
    from inspection_engine import EngineConfig, InspectionEngine, ProcessingStatus
    from inspection_engine.testing import primary_response, synthetic_input

    item, truth, _ = synthetic_input()
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "0"}, json={"error": {"message": "slow down"}})
        return httpx.Response(200, json=ok_body(json.dumps(primary_response(truth)),
                                                usage={"prompt_tokens": 2000, "completion_tokens": 300,
                                                       "total_tokens": 2300}))

    cfg = EngineConfig(provider="abby", abby={"api_key": KEY},
                       concurrency={"backoff_base_s": 0.001, "backoff_max_s": 0.01})
    engine = InspectionEngine(cfg, transport=httpx.MockTransport(handler))
    result = engine.inspect_sync(item)
    assert result.status == ProcessingStatus.COMPLETE
    assert result.metrics.provider_attempts == 2 and result.metrics.provider_retries == 1
    assert result.metrics.total_tokens == 2300 and result.provenance.endpoint_host == "api.abby.abb.com"
    assert result.provenance.model_reported == "gemini-3.8-flash"
    assert KEY not in result.model_dump_json()
