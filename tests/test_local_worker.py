import os
import subprocess
import sys
import threading

from django.core.management import get_commands

from apps.inspections import local_worker


def test_development_key_enables_workflows_without_enabling_testing():
    env = os.environ.copy()
    env.update({
        "PANELSIGHT_ENV": "development",
        "PANELSIGHT_ABBY_API_KEY": "unit-test-only",
        "PANELSIGHT_REFERENCE_LIVE_ENABLED": "auto",
        "PANELSIGHT_INSPECTION_LIVE_ENABLED": "auto",
    })
    script = (
        "from panelsight.settings import development, testing; "
        "print(development.REFERENCE_LIVE_ENABLED, development.INSPECTION_LIVE_ENABLED, "
        "development.LOCAL_INFERENCE_AUTOSTART, testing.REFERENCE_LIVE_ENABLED, "
        "testing.INSPECTION_LIVE_ENABLED, testing.LOCAL_INFERENCE_AUTOSTART)"
    )
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, check=True)
    assert result.stdout.strip() == "True True True False False False"


def test_runserver_uses_local_worker_command():
    assert get_commands()["runserver"] == "apps.inspections"


def test_local_worker_starts_only_after_wake_and_stops(settings, tmp_path, monkeypatch):
    settings.LOCAL_INFERENCE_AUTOSTART = True
    settings.REFERENCE_LIVE_ENABLED = True
    settings.INSPECTION_LIVE_ENABLED = True
    settings.EVIDENCE_ROOT = tmp_path
    started = threading.Event()

    async def fake_worker(*args, **kwargs):
        import asyncio

        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr("apps.inspections.worker.unified_config", lambda **kwargs: object())
    monkeypatch.setattr("apps.inspections.worker.run_unified", fake_worker)
    local_worker.enable_local_worker()
    try:
        assert not started.is_set()
        local_worker.wake_local_worker()
        assert started.wait(5)
        local_worker.wake_local_worker()
    finally:
        local_worker.stop_local_worker()
    assert not local_worker.local_worker_available()
