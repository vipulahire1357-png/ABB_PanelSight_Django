"""Redaction of secrets and sensitive content for logs, errors and stored diagnostics."""
from __future__ import annotations

import logging
import re
from typing import Iterable

_PATTERNS = [
    (re.compile(r"(?i)(authorization|api[-_]?key|x-api-key|token|secret|password)(\s*[:=]\s*)(\"?)[^\s\",;]+"),
     r"\1\2\3[REDACTED]"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 [REDACTED]"),
    (re.compile(r"data:[a-z]+/[a-z0-9.+-]+;base64,[A-Za-z0-9+/=]+"), "[IMAGE-DATA-REDACTED]"),
    # Long base64-looking runs (image payloads or keys)
    (re.compile(r"[A-Za-z0-9+/]{200,}={0,2}"), "[BASE64-REDACTED]"),
]
MAX_LEN = 2000


def redact(value: object, secrets: Iterable[str] = (), *, max_len: int = MAX_LEN) -> str:
    """Return a string with known secrets, credentials and image payloads removed."""
    text = "" if value is None else str(value)
    for secret in secrets:
        if secret and len(secret) >= 4:
            text = text.replace(secret, "[REDACTED]")
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    if len(text) > max_len:
        text = text[:max_len] + "...[truncated]"
    return text


class RedactingFilter(logging.Filter):
    """Logging filter that redacts configured secrets from engine log records."""

    def __init__(self, secrets: Iterable[str] = ()):
        super().__init__()
        self._secrets = [s for s in secrets if s]

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - malformed record
            return True
        record.msg = redact(message, self._secrets)
        record.args = ()
        return True
