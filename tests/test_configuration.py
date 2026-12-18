import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from django.core.exceptions import ImproperlyConfigured

from panelsight.settings import environment

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def isolated_dir():
    with tempfile.TemporaryDirectory(prefix="panelsight-test-") as directory:
        yield Path(directory)


def production_env(tmp_path):
    env = {key: val for key, val in os.environ.items()
           if not key.startswith("PANELSIGHT_") and key != "DJANGO_SETTINGS_MODULE"}
    env.update({
        "PANELSIGHT_ENV": "production",
        "PANELSIGHT_DJANGO_SECRET": secrets.token_urlsafe(64),
        "PANELSIGHT_DEBUG": "false",
        "PANELSIGHT_ALLOWED_HOSTS": "panelsight.example",
        "PANELSIGHT_DATABASE_PATH": str(tmp_path / "production.sqlite3"),
        "PANELSIGHT_MEDIA_ROOT": str(tmp_path / "media"),
        "PANELSIGHT_EVIDENCE_ROOT": str(tmp_path / "evidence"),
        "PANELSIGHT_HSTS_SECONDS": "31536000",
        "PANELSIGHT_HSTS_INCLUDE_SUBDOMAINS": "true",
        "PANELSIGHT_HSTS_PRELOAD": "true",
        "PANELSIGHT_CSRF_TRUSTED_ORIGINS": "https://panelsight.example",
    })
    return env


def run_check(env):
    return subprocess.run([sys.executable, "manage.py", "check", "--deploy"], cwd=ROOT,
                          env=env, capture_output=True, text=True, timeout=30)


def test_production_deployment_checks(isolated_dir):
    result = run_check(production_env(isolated_dir))
    assert result.returncode == 0, result.stderr
    assert "no issues" in result.stdout, result.stderr


@pytest.mark.parametrize(("name", "value"), [
    ("PANELSIGHT_DJANGO_SECRET", ""),
    ("PANELSIGHT_DEBUG", "true"),
    ("PANELSIGHT_ALLOWED_HOSTS", "*"),
    ("PANELSIGHT_DATABASE_PATH", "relative.sqlite3"),
    ("PANELSIGHT_CSRF_TRUSTED_ORIGINS", "http://panelsight.example"),
    ("PANELSIGHT_HSTS_SECONDS", "-1"),
])
def test_production_rejects_unsafe_configuration(isolated_dir, name, value):
    env = production_env(isolated_dir)
    env[name] = value
    result = run_check(env)
    assert result.returncode != 0
    assert "ImproperlyConfigured" in result.stderr
    assert env["PANELSIGHT_DJANGO_SECRET"] not in result.stderr or not env["PANELSIGHT_DJANGO_SECRET"]


def test_local_secret_is_generated_and_preserved(isolated_dir, monkeypatch):
    monkeypatch.setattr(environment, "BASE_DIR", isolated_dir)
    monkeypatch.delenv("PANELSIGHT_DJANGO_SECRET", raising=False)
    first = environment.local_secret()
    assert len(first) >= 50
    assert environment.local_secret() == first
    monkeypatch.setenv("PANELSIGHT_DJANGO_SECRET", "configured-value")
    assert environment.local_secret() == "configured-value"
    assert (isolated_dir / ".local" / "secret-key").read_text() == first


def test_boolean_rejects_typo(monkeypatch):
    monkeypatch.setenv("PANELSIGHT_DEBUG", "maybe")
    with pytest.raises(ImproperlyConfigured):
        environment.boolean("DEBUG")
