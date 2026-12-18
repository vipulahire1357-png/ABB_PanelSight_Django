"""Measure sequential and shared-engine panel perception with simulated latency."""

import argparse
import asyncio
import json

from inspection_engine import EngineConfig, InferenceOptions

from .benchmark import dataset, run_config, simulated_provider


async def benchmark(devices=6, latency=0.1, concurrency=3, width=900, height=1100):
    items = dataset(devices, width, height)
    config = EngineConfig(concurrency={"max_concurrent_requests": concurrency,
                                       "max_concurrent_images": concurrency, "max_retries": 0})
    options = InferenceOptions(purpose="inspection", use_cache=False, targeted_verification=False)
    result = {"devices": devices, "simulated_latency_s": latency, "concurrency": concurrency,
              "note": "Engine processing includes local image work. No network, tokens or cost measured."}
    for name, concurrent in (("sequential", False), ("concurrent", True)):
        provider = simulated_provider(items, latency)
        result[name] = await run_config(items, provider, config, concurrent=concurrent, options=options)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--devices", type=int, default=6)
    parser.add_argument("--latency", type=float, default=0.1)
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--width", type=int, default=900)
    parser.add_argument("--height", type=int, default=1100)
    args = parser.parse_args()
    if not 1 <= args.devices <= 32 or not 1 <= args.concurrency <= 8 or not 0 <= args.latency <= 10:
        parser.error("Use 1–32 devices, 1–8 concurrency and 0–10 seconds latency.")
    if not 128 <= args.width <= 2048 or not 128 <= args.height <= 2048:
        parser.error("Width and height must be between 128 and 2048.")
    print(json.dumps(asyncio.run(benchmark(**vars(args))), indent=2))


if __name__ == "__main__":
    main()
