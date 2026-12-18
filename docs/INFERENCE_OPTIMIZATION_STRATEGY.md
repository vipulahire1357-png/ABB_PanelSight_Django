# Inference optimization strategy

## Tight regions

The primary request uses the validated Phase 2 crop. The default outbound profile preserves PNG pixels and caps the long side at 2048 pixels. Every resize records its exact horizontal and vertical scale. Targeted verification creates secondary regions from the validated crop and records their offsets and scaling. Pixel boxes use exclusive right and bottom edges.

JPEG and WebP profiles are available for controlled evaluation. Compare OCR accuracy on approved representative images before using lossy encoding or smaller resolutions in production. Byte savings do not establish token or accuracy savings.

## Set of Mark

OpenCV renders numbered boxes on derivative images. Each number maps to one observation ID. Targeted OCR asks for the numbered object and checks the returned marker. Unplaceable labels and overlapping marks are rejected. The original crop remains immutable. Verification is disabled by default.

## Prompt and context caching

Static prompts have version identifiers and hashes. Dynamic content contains image dimensions or a marker number. Reference answers never enter the prompts. The bounded in-memory cache keys include authorization scope, crop and outbound hashes, prompt and schema versions, provider configuration, model and image profile. Verification keys include the region and overlay identity. Entries expire by TTL and can be invalidated by scope. A bypass forces a fresh request and replaces a successful entry.

The cache is process-local. Gateway context caching is unavailable until the gateway owner confirms support. Provider-reported cached token counts are recorded when present.

## Structured output

The default uses the reference JSON object response mode. The engine independently validates the response, rejects malformed JSON and converts coordinates deterministically. Strict JSON Schema and minimal reasoning are available only after explicit capability confirmation. No reasoning or temperature parameter is sent by default.

## Bounded concurrency

Each engine lifecycle shares request, image and verification limits, a connection pool, a rate-limit cooldown and an in-flight deduplication table. Budgets count attempts. Operation deadlines include queue waits and provider time. Cancellation releases slots and cancels orphaned work. Retries are bounded and ambiguous outcomes are not retried by default.

Inspection Setup uses a durable attempt UUID and one shared engine in a single-host
worker. The worker and live operator command hold the same OS admission lock.
Reanalysis bypasses cache reads. Automatic retries are disabled for reference
generation. An interrupted or ambiguous attempt requires a recorded reconciliation
before another request. The engine may use bounded targeted verification when
explicitly enabled. It remains disabled by default.

All participating processes must share the same private evidence root on one host.
Independent hosts have independent locks and caches. A multi-host deployment needs
distributed admission coordination and a shared quota policy.

## Offline evaluation

Run the synthetic benchmark from PowerShell.

```powershell
.\.venv\Scripts\python.exe -m validation.benchmark --images 6 --width 900 --height 1100 --latency 0.05
```

The benchmark measures local processing, request counts, cache hits and simulated latency. It cannot establish model accuracy or live cost. Use approved labelled images and gateway-reported usage for a future evaluation.

## Panel processing

The unified worker alternates reference and device claims when both queues have
work. It shares one engine, connection pool, request scheduler, image slots and
process-local cache. Device cache scopes include the submitted device UUID.
Each primary request receives its verified device crop and no reference answers.
Targeted verification remains opt-in and shares the same request limits and
per-image budget. Automatic provider retries are disabled in the worker.
The reference-only command and live operator command use the same host lock.
All processes must share one evidence root on one host.

Measure a simulated panel run with

~~~powershell
.\.venv\Scripts\python.exe -m validation.panel_benchmark --devices 6 --latency 0.15 --concurrency 3 --width 900 --height 1100
~~~

This engine-level benchmark includes local preprocessing and simulated provider
latency. It measures wall time, requests and maximum in-flight requests.
Live latency, cost and recognition accuracy require separate authorized evaluation.
