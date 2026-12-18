"""Offline benchmark harness.

Compares engine configurations on synthetic images with a simulated provider. What is
measured is real (encoding time, outbound bytes, request counts, cache behaviour, wall time
under a FIXED simulated provider latency, scheduler concurrency). What is simulated is the
provider: its latency is a parameter and its answers come from synthetic ground truth.
Provider accuracy, token consumption and cost can only be measured with the opt-in live
harness (``validation/live_benchmark.py``) on authorised representative images.

Usage:
    python -m validation.benchmark --images 6 --latency 0.05 --output benchmark_results.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import platform
import re
import statistics
import time
from typing import Any

from inspection_engine import EngineConfig, InferenceOptions, InspectionEngine
from inspection_engine.config import OutboundProfile
from inspection_engine.providers.fake import FakeProvider
from inspection_engine.testing import primary_response, synthetic_input

PROFILES = {
    "png_original": OutboundProfile(name="png_original", max_long_side=None, format="png"),
    "png_2048": OutboundProfile(name="png_2048", max_long_side=2048, format="png"),
    "png_1024": OutboundProfile(name="png_1024", max_long_side=1024, format="png"),
    "jpeg92_1536": OutboundProfile(name="jpeg92_1536", max_long_side=1536, format="jpeg", jpeg_quality=92),
    "jpeg85_1024": OutboundProfile(name="jpeg85_1024", max_long_side=1024, format="jpeg", jpeg_quality=85),
    "webp90_1024": OutboundProfile(name="webp90_1024", max_long_side=1024, format="webp", jpeg_quality=90),
}


def dataset(n: int, width: int, height: int):
    items = []
    for i in range(n):
        item, truth, _ = synthetic_input(seed=i, width=width + 40 * i, height=height, device_id=f"BAR{i + 1}",
                                         upper=[f"-BAR{i + 1}-{k}" for k in (1, 3, 5, 7)],
                                         lower=[f"-BAR{i + 1}-{k}" for k in (15, 16, 17)])
        items.append((item, truth))
    return items


def simulated_provider(items, latency: float, uncertain_every: int = 3) -> FakeProvider:
    """Answers from synthetic truth; every ``uncertain_every``-th ferrule is reported ambiguous so that
    the verification path is exercised. Verification answers are 'illegible' so no uncertainty is resolved."""
    truths = [t for _, t in items]

    def match(width: int, height: int):
        return min(truths, key=lambda t: abs(t.width / t.height - width / height))

    def responder(req):
        if req.operation == "primary":
            img = req.images[0]
            truth = match(img.width, img.height)
            names = [n for n, _ in truth.upper + truth.lower]
            statuses = {n: "ambiguous" for k, n in enumerate(names) if k % uncertain_every == 0}
            return primary_response(truth, statuses=statuses)
        marker = int(re.search(r"marker to (\d+)", req.dynamic_suffix).group(1))
        return {"marker": marker, "text": None, "legibility": "illegible", "status": "unreadable"}

    # Token usage is intentionally not simulated: token figures are never fabricated.
    return FakeProvider(responder, latency_s=latency)


async def run_config(items, provider, config: EngineConfig, *, concurrent: bool, options: InferenceOptions,
                     repeat: int = 1) -> dict[str, Any]:
    async with InspectionEngine(config, provider=provider) as engine:
        t0 = time.perf_counter()
        results = []
        for _ in range(repeat):
            inputs = [item.model_copy(update={"options": options}) for item, _ in items]
            if concurrent:
                results.extend(await engine.inspect_batch(inputs))
            else:
                for x in inputs:
                    results.append(await engine.inspect(x))
        wall = time.perf_counter() - t0
    m = [r.metrics for r in results]
    return {
        "images": len(results),
        "wall_s": round(wall, 4),
        "provider_requests": sum(x.provider_requests for x in m),
        "cache_hits": sum(x.cache_hits for x in m),
        "request_bytes_total": sum(x.request_bytes for x in m),
        "image_bytes_mean": round(statistics.mean(x.image_bytes_sent for x in m if x.image_bytes_sent) if
                                  any(x.image_bytes_sent for x in m) else 0),
        "preprocessing_ms_mean": round(statistics.mean(x.preprocessing_ms for x in m), 2),
        "outbound": f"{m[0].outbound_width}x{m[0].outbound_height}",
        "max_in_flight": provider.max_in_flight,
        "verifications": sum(len(r.verifications) for r in results),
        "statuses": {s: sum(1 for r in results if r.status.value == s) for s in
                     ("complete", "partial", "review_required", "error")},
        "tokens_reported": any(x.total_tokens is not None for x in m),
    }


async def main_async(args) -> dict[str, Any]:
    items = dataset(args.images, args.width, args.height)
    out: dict[str, Any] = {
        "environment": {"python": platform.python_version(), "platform": platform.platform()},
        "parameters": vars(args),
        "note": "Simulated provider. Latency is a fixed parameter; tokens/accuracy/cost are not measured.",
        "scenarios": {},
    }
    base = EngineConfig(concurrency={"max_concurrent_requests": args.concurrency,
                                     "max_concurrent_images": args.concurrency})
    no_cache = InferenceOptions(use_cache=False)

    def provider():
        return simulated_provider(items, args.latency)

    sc = out["scenarios"]
    sc["primary_only_sequential"] = await run_config(items, provider(), base, concurrent=False, options=no_cache)
    sc["primary_only_concurrent"] = await run_config(items, provider(), base, concurrent=True, options=no_cache)
    verify_cfg = base.model_copy(update={"verification": base.verification.model_copy(
        update={"enabled": True, "max_requests_per_image": 4})})
    sc["primary_plus_verification_som"] = await run_config(items, provider(), verify_cfg, concurrent=True,
                                                           options=no_cache)
    nosom = verify_cfg.model_copy(update={"verification": verify_cfg.verification.model_copy(
        update={"use_set_of_mark": False})})
    sc["primary_plus_verification_no_som"] = await run_config(items, provider(), nosom, concurrent=True,
                                                              options=no_cache)
    sc["cached_second_pass"] = await run_config(items, provider(), base, concurrent=True,
                                                options=InferenceOptions(), repeat=2)
    for name, profile in PROFILES.items():
        sc[f"profile_{name}"] = await run_config(items, provider(), base, concurrent=True,
                                                 options=InferenceOptions(use_cache=False, outbound=profile))
    return out


def to_markdown(data: dict[str, Any]) -> str:
    lines = ["| Scenario | Images | Wall s | Provider requests | Cache hits | Mean image bytes | Outbound | "
             "Prep ms | Max in flight | Verifications |", "|" + " --- |" * 10]
    for name, r in data["scenarios"].items():
        lines.append(f"| {name} | {r['images']} | {r['wall_s']} | {r['provider_requests']} | {r['cache_hits']} | "
                     f"{r['image_bytes_mean']} | {r['outbound']} | {r['preprocessing_ms_mean']} | "
                     f"{r['max_in_flight']} | {r['verifications']} |")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--images", type=int, default=6)
    parser.add_argument("--width", type=int, default=1600)
    parser.add_argument("--height", type=int, default=2000)
    parser.add_argument("--latency", type=float, default=0.05, help="simulated provider latency in seconds")
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--output", default=None)
    args = parser.parse_args(argv)
    data = asyncio.run(main_async(args))
    print(to_markdown(data))
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
