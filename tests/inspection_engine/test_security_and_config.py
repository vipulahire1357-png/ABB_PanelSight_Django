"""Redaction, configuration adapter, import hygiene, prompt independence and annotation."""
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from inspection_engine import (
    EngineConfig,
    InspectionEngine,
    config_from_django_settings,
    config_from_panelsight,
)
from inspection_engine.annotation import annotate
from inspection_engine.exceptions import ConfigError
from inspection_engine.prompts import PRIMARY_STATIC, SYSTEM_PROMPT, TARGETED_OCR_STATIC
from inspection_engine.redaction import RedactingFilter, redact
from inspection_engine.testing import primary_response, synthetic_input

from .conftest import run

ROOT = Path(__file__).resolve().parents[2]


def test_redaction_patterns():
    secret = "abcd1234SECRETKEY"
    text = (f"Authorization: Bearer {secret} api_key={secret} token: zzzzzzzzzz "
            f"data:image/png;base64,{'A' * 300} {'Q' * 400}")
    out = redact(text, [secret])
    assert secret not in out and "zzzzzzzzzz" not in out
    assert "[IMAGE-DATA-REDACTED]" in out and "Q" * 400 not in out
    assert len(redact("x" * 5000)) < 2100


def test_logging_filter_redacts():
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "key=%s", ("s3cr3t-value-123",), None)
    RedactingFilter(["s3cr3t-value-123"]).filter(record)
    assert "s3cr3t-value-123" not in record.getMessage()


def test_config_adapter_maps_panelsight_namespace():
    env = {
        "PANELSIGHT_INFERENCE_PROVIDER": "abby", "PANELSIGHT_ABBY_BASE_URL": "https://api.abby.abb.com",
        "PANELSIGHT_ABBY_API_KEY": "k-123456", "PANELSIGHT_ABBY_MODEL": "gemini-3.8-flash",
        "PANELSIGHT_TARGETED_VERIFICATION_ENABLED": "true", "PANELSIGHT_INFERENCE_MAX_CONCURRENCY": "5",
        "PANELSIGHT_INFERENCE_OUTBOUND_MAX_SIDE": "original", "PANELSIGHT_IMAGE_MAX_BYTES": "1000000",
        "PANELSIGHT_ABBY_REASONING_EFFORT": "", "UNRELATED": "x",
    }
    cfg = config_from_panelsight(env)
    assert cfg.provider == "abby" and cfg.abby.has_api_key() and cfg.verification.enabled
    assert cfg.concurrency.max_concurrent_requests == 5 and cfg.outbound.max_long_side is None
    assert cfg.limits.max_bytes == 1_000_000 and cfg.abby.reasoning_effort is None
    redacted = json.dumps(cfg.redacted())
    assert "k-123456" not in redacted and "k-123456" not in repr(cfg)


def test_config_defaults_need_no_key_and_disable_paid_verification():
    cfg = config_from_panelsight({})
    assert cfg.provider == "abby" and not cfg.verification.enabled and not cfg.abby.has_api_key()
    assert cfg.abby.endpoint == "https://api.abby.abb.com/api/v1/chat/completions"
    assert cfg.abby.model == "gemini-3.8-flash" and cfg.abby.response_format == "json_object"


def test_config_errors():
    with pytest.raises(ConfigError):
        config_from_panelsight({"PANELSIGHT_TARGETED_VERIFICATION_ENABLED": "maybe"})
    with pytest.raises(ConfigError):
        config_from_panelsight({"PANELSIGHT_ABBY_BASE_URL": "http://insecure"})
    with pytest.raises(ConfigError):
        config_from_panelsight({"PANELSIGHT_INFERENCE_PROVIDER": "gemini"})  # no direct Gemini adapter


def test_django_settings_adapter():
    class Settings:
        INFERENCE_PROVIDER = "abby"
        ABBY_CONFIG = {"base_url": "https://api.abby.abb.com", "api_key": "k-999999", "model": "gemini-3.8-flash"}
        IMAGE_MAX_BYTES = 123456
        IMAGE_MAX_PIXELS = 1000000
        IMAGE_MAX_SIDE = 5000
        IMAGE_MIN_CROP_SIDE = 32
        INSPECTION_ENGINE = {"PANELSIGHT_INFERENCE_CACHE_TTL_SECONDS": "60"}
    cfg = config_from_django_settings(Settings())
    assert cfg.limits.max_bytes == 123456 and cfg.cache.ttl_seconds == 60 and cfg.abby.has_api_key()


def test_import_without_django_key_or_network():
    code = ("import sys, inspection_engine, inspection_engine.engine, inspection_engine.providers.abby;"
            "assert 'django' not in sys.modules; print('ok')")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PANELSIGHT_")}
    env["PYTHONPATH"] = str(ROOT)
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True)
    assert out.stdout.strip() == "ok", out.stderr


def test_engine_construction_without_key_is_safe():
    InspectionEngine(EngineConfig(provider="abby"))  # must not raise


def test_prompts_have_no_reference_or_context_leakage(make_provider):
    item, truth, _ = synthetic_input()
    item = item.model_copy(update={"context": {"golden_reference": {"device_id": "EXPECTED-XYZ"}}})
    p = make_provider(primary_response(truth))

    async def main():
        async with InspectionEngine(EngineConfig(), provider=p) as eng:
            await eng.inspect(item)
    run(main())
    sent = p.requests[0]
    blob = sent.system + sent.static_prefix + sent.dynamic_suffix
    assert "EXPECTED-XYZ" not in blob
    assert "PASS" not in PRIMARY_STATIC and "FAIL" not in PRIMARY_STATIC
    assert "Do not name or classify the device" in PRIMARY_STATIC
    assert "Never infer" in TARGETED_OCR_STATIC and SYSTEM_PROMPT


def test_static_prefix_is_identical_across_requests(make_provider):
    a, ta, _ = synthetic_input(seed=1)
    b, tb, _ = synthetic_input(seed=2, device_id="QF7")
    p = make_provider(lambda req: primary_response(ta))

    async def main():
        async with InspectionEngine(EngineConfig(), provider=p) as eng:
            await eng.inspect(a)
            await eng.inspect(b)
    run(main())
    assert p.requests[0].static_prefix == p.requests[1].static_prefix
    assert p.requests[0].system == p.requests[1].system


def test_annotation_is_derivative_and_has_no_verdict(make_provider):
    item, truth, rgb = synthetic_input()
    p = make_provider(primary_response(truth, statuses={"-BAR1-3": "ambiguous"}))
    eng = InspectionEngine(EngineConfig(), provider=p)
    result = eng.inspect_sync(item)
    before = rgb.copy()
    out = annotate(rgb, result)
    assert np.array_equal(rgb, before) and out.shape == rgb.shape and not np.array_equal(out, rgb)
