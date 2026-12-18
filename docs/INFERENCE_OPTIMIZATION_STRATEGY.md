# Inference optimization strategy

These requirements guide future implementation and integration. Phase 2 adds local image acquisition and preparation. It performs no inference or provider communication.

## A. Tight ROI cropping

Prefer device, terminal-row or suspect-region crops when they preserve the information needed for recognition. Retain sufficient pixel resolution for OCR. Record source identity, crop bounds, scale and orientation so observations can be mapped back to source coordinates. Keep the source evidence immutable.

Benchmark representative images against full-image requests. Measure end-to-end latency, image-token usage and recognition accuracy before adopting a crop strategy. Include cases with context outside the crop and fall back to a larger region when necessary.

Phase 2 extracts the operator-selected ROI at normalized source resolution and writes a lossless PNG. The original bytes are preserved. `compose_crops`, `box_to_crop` and `box_to_source` support future secondary regions and source mapping. No resizing occurs in the stored ROI.

## B. Set-of-Mark visual overlays

Support future numbered bounding-box overlays generated in Python with OpenCV. Associate each marker with a stable observation identifier and record the coordinate transformation. Use a separate derivative image for targeted verification. Preserve the original evidence and record the overlay version and source identity.

Phase 2 supplies half-open pixel boxes and immutable crop hashes. Overlay generation remains a Phase 3 integration.

## C. Prompt and context caching

Version stable prompts and static rules. Confirm actual model and gateway support before using implicit or explicit provider caching. Cache keys must include prompt version, provider, model, image identity and reference version where applicable. Enforce confidentiality, access scope, retention and invalidation requirements.

Phase 2 supplies source, normalized and crop SHA-256 values and opaque identities. No provider cache is created.

Golden Reference context may be supplied for targeted comparison or verification. Primary OCR extraction must remain independent of expected answers to avoid bias.

## D. Strict structured outputs and minimal thinking

Use `response_schema` or the ABBY gateway’s supported equivalent for compact JSON. Confirm supported controls per provider and model. Use minimal reasoning for straightforward OCR and verification when supported and when accuracy remains acceptable.

Validate every response independently against the application schema, including identifiers, ranges, coordinates and required fields. Handle refusals, malformed responses and unsupported capabilities explicitly. Keep raw sensitive responses out of ordinary logs.

The Phase 2 acquisition contract is a versioned, serializable dataclass. It contains no provider-specific output controls.

## E. Bounded asynchronous concurrency

Use `asyncio` with configurable concurrency limits for independent device images or suspect crops. Apply request and overall timeouts, bounded retries with backoff, and provider rate limits. Only retry eligible failures.

Derive a durable request identity from the evidence, operation, prompt, model and relevant reference versions. Coordinate in-flight and completed requests to prevent duplicate paid calls, including after restarts. Bound queues and bursts, record outcomes and handle cancellation. Measure latency and cost under realistic load before choosing limits.

Phase 2 decoding, coordinate mapping, cropping and quality functions accept explicit inputs. Future orchestration must bound concurrent memory use and account for full-resolution image buffers. No inference workers run in Phase 2.

## Integration gates

Confirm gateway capabilities, data handling and authorization with the deployment owner. Establish representative evaluation data, accuracy thresholds and observability before enabling paid inference. No provider credentials are required for Phase 1.
