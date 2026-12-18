"""Version-controlled prompts. Static prefixes first, dynamic content last.

Golden Reference data is never included in primary extraction or targeted OCR prompts.
Any change to the static text must bump the corresponding version constant; the prompt
hash is recorded in provenance and in cache keys.
"""
from __future__ import annotations

import hashlib

from .primary import PRIMARY_PROMPT_VERSION, PRIMARY_STATIC, SYSTEM_PROMPT, primary_dynamic
from .targeted import (
    PRESENCE_PROMPT_VERSION,
    PRESENCE_STATIC,
    TARGETED_OCR_PROMPT_VERSION,
    TARGETED_OCR_STATIC,
    presence_dynamic,
    targeted_ocr_dynamic,
)


def prompt_sha256(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


__all__ = [
    "SYSTEM_PROMPT", "PRIMARY_PROMPT_VERSION", "PRIMARY_STATIC", "primary_dynamic",
    "TARGETED_OCR_PROMPT_VERSION", "TARGETED_OCR_STATIC", "targeted_ocr_dynamic",
    "PRESENCE_PROMPT_VERSION", "PRESENCE_STATIC", "presence_dynamic", "prompt_sha256",
]
