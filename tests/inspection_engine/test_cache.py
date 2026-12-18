from inspection_engine.cache import CachedEntry, MemoryInferenceCache, cache_key
from inspection_engine.config import CacheConfig


def key(scope="u:1", **kw):
    comp = {"crop_sha256": "a" * 64, "prompt_version": "primary.v1", "model": "m", "provider": "abby",
            "outbound": {"max_long_side": 2048}, "provider_schema": "provider.primary.v1"}
    comp.update(kw)
    return cache_key(scope=scope, operation="primary", components=comp)


def test_no_scope_no_cache():
    assert key(scope=None) is None and key(scope="") is None


def test_key_sensitivity():
    base = key()
    for change in ({"crop_sha256": "b" * 64}, {"prompt_version": "primary.v2"}, {"model": "m2"},
                   {"provider": "other"}, {"outbound": {"max_long_side": 1024}},
                   {"provider_schema": "provider.primary.v2"}):
        assert key(**change) != base
    assert key(scope="u:2") != base
    assert key() == base  # deterministic


def test_scope_isolation_and_invalidation():
    c = MemoryInferenceCache(CacheConfig())
    c.set(key("u:1"), CachedEntry({"x": 1}, None))
    assert c.get(key("u:2")) is None
    assert c.get(key("u:1")).payload == {"x": 1}
    assert c.invalidate_scope("u:1") == 1 and c.get(key("u:1")) is None


def test_ttl_and_lru_bounds():
    now = [0.0]
    c = MemoryInferenceCache(CacheConfig(ttl_seconds=10, max_entries=2), clock=lambda: now[0])
    c.set("a", CachedEntry({"v": 1}, None))
    c.set("b", CachedEntry({"v": 2}, None))
    c.get("a")
    c.set("c", CachedEntry({"v": 3}, None))  # evicts least recently used "b"
    assert c.get("b") is None and c.get("a") is not None and len(c) == 2
    now[0] = 11
    assert c.get("a") is None


def test_entries_are_copies_and_size_bounded():
    c = MemoryInferenceCache(CacheConfig(max_entry_bytes=1024))
    payload = {"x": [1]}
    c.set("k", CachedEntry(payload, None))
    payload["x"].append(2)
    got = c.get("k")
    got.payload["x"].append(3)
    assert c.get("k").payload == {"x": [1]}
    c.set("big", CachedEntry({"x": "y" * 5000}, None))
    assert c.get("big") is None
