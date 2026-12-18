"""Environment parsing shared by the settings profiles."""
import os
import secrets
import time
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / ".env", override=False)


def value(name, default=""):
    return os.environ.get("PANELSIGHT_" + name, default).strip()


def boolean(name, default=False):
    raw = value(name, str(default)).lower()
    if raw not in {"true", "false", "1", "0", "yes", "no"}:
        raise ImproperlyConfigured(f"PANELSIGHT_{name} must be a boolean.")
    return raw in {"true", "1", "yes"}


def items(name, default=""):
    return [part.strip() for part in value(name, default).split(",") if part.strip()]


def path(name, default):
    candidate = Path(value(name, default))
    return (candidate if candidate.is_absolute() else BASE_DIR / candidate).resolve()


def local_secret():
    """Create once with exclusive access. Never replace an existing key."""
    configured = value("DJANGO_SECRET")
    if configured:
        return configured
    directory = BASE_DIR / ".local"
    directory.mkdir(mode=0o700, exist_ok=True)
    target = directory / "secret-key"
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        # Another process may still be writing the newly created key.
        for _ in range(20):
            if target.stat().st_size:
                break
            time.sleep(0.05)
    else:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(secrets.token_urlsafe(64))
    key = target.read_text(encoding="utf-8").strip()
    if not key:
        raise ImproperlyConfigured("Local secret file is empty. Restore a valid key securely.")
    return key
