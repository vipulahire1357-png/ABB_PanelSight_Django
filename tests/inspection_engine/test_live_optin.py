"""The supplied live smoke is exercised with a mocked gateway during pytest."""

import httpx
import pytest

from inspection_engine import InspectionEngine, ProcessingStatus
from inspection_engine.config import AbbyConfig, EngineConfig
from inspection_engine.exceptions import ProviderResponseError
from inspection_engine.providers.abby import AbbyProvider
from inspection_engine.testing import primary_response, synthetic_input

from .conftest import run
from .test_abby_provider import KEY, ok_body, req, send


def test_gateway_smoke_uses_mock_transport():
    item, truth, _ = synthetic_input()
    calls = []

    def handler(request):
        import json

        calls.append(request)
        return httpx.Response(200, json=ok_body(content=json.dumps(primary_response(truth))))

    config = EngineConfig(provider="abby", abby=AbbyConfig(api_key=KEY))
    engine = InspectionEngine(config, transport=httpx.MockTransport(handler))
    result = engine.inspect_sync(item)
    assert result.status == ProcessingStatus.COMPLETE
    assert len(calls) == 1 and calls[0].url.host == "api.abby.abb.com"


def test_credential_echo_is_rejected():
    provider = AbbyProvider(
        AbbyConfig(api_key=KEY),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=ok_body(content=KEY))),
    )
    with pytest.raises(ProviderResponseError, match="credential-bearing"):
        run(send(provider, req()))
