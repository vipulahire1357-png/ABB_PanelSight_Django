"""Scoped application-level inference cache (Technique 3).

Keys are SHA-256 digests over every input that can change a provider answer: authorization
scope, operation, image hashes, prompt version and hash, provider schema version, provider,
model, response format, preprocessing profile and verification configuration.
Only validated, successful provider payloads are stored. Failures are never cached.
Without an authorization scope nothing is cached or read, so results cannot leak across
unauthorized scopes. Golden Reference data is never part of primary or OCR keys because it
is never part of those prompts.

The in-memory backend is process-local. Codex may implement :class:`InferenceCache` over a
durable store; the key contract stays the same.
"""
from __future__ import annotations

import copy
import hashlib
import json
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Protocol

from .config import CacheConfig

CACHE_KEY_VERSION = "cachekey.v1"


@dataclass(frozen=True)
class CachedEntry:
    payload: dict[str, Any]
    model_reported: str | None
    created_at: float = field(default_factory=time.time)
    usage: dict[str, Any] = field(default_factory=dict)


class InferenceCache(Protocol):
    def get(self, key: str) -> CachedEntry | None:
        ...

    def set(self, key: str, entry: CachedEntry) -> None:
        ...

    def invalidate_scope(self, scope: str) -> int:
        ...


def cache_key(*, scope: str | None, operation: str, components: dict[str, Any]) -> str | None:
    """Return a scoped cache key, or None when caching must not be used (no scope)."""
    if not scope:
        return None
    material = {"v": CACHE_KEY_VERSION, "scope": scope, "operation": operation, **components}
    canonical = json.dumps(material, sort_keys=True, separators=(",", ":"), default=str, allow_nan=False)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    scope_tag = hashlib.sha256(scope.encode("utf-8")).hexdigest()[:16]
    return f"{scope_tag}:{operation}:{digest}"


class MemoryInferenceCache:
    """Bounded TTL + LRU cache. Thread-safe. Stores deep copies."""

    def __init__(self, config: CacheConfig | None = None, *, clock=time.monotonic):
        self._config = config or CacheConfig()
        self._clock = clock
        self._data: OrderedDict[str, tuple[float, CachedEntry]] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0
        self.evictions = 0

    def __len__(self) -> int:
        return len(self._data)

    def get(self, key: str) -> CachedEntry | None:
        with self._lock:
            item = self._data.get(key)
            if item is None:
                self.misses += 1
                return None
            expires, entry = item
            if self._clock() >= expires:
                del self._data[key]
                self.misses += 1
                return None
            self._data.move_to_end(key)
            self.hits += 1
            return copy.deepcopy(entry)

    def set(self, key: str, entry: CachedEntry) -> None:
        size = len(json.dumps(entry.payload, separators=(",", ":"), allow_nan=False))
        if size > self._config.max_entry_bytes:
            return
        with self._lock:
            self._data[key] = (self._clock() + self._config.ttl_seconds, copy.deepcopy(entry))
            self._data.move_to_end(key)
            while len(self._data) > self._config.max_entries:
                self._data.popitem(last=False)
                self.evictions += 1

    def invalidate_scope(self, scope: str) -> int:
        tag = hashlib.sha256(scope.encode("utf-8")).hexdigest()[:16] + ":"
        with self._lock:
            keys = [k for k in self._data if k.startswith(tag)]
            for k in keys:
                del self._data[k]
        return len(keys)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
