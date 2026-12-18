## 1. Role and objective

Act as a principal AI engineer, computer vision engineer, Python architect and industrial inspection systems developer.

Develop Phase 3 of ABB PanelSight: a production-oriented, standalone, reusable Common Inspection Engine for industrial electrical device inspection.

You have read-only access to the GitHub repositories. Develop the complete module in your own execution environment, test it, package it as a ZIP and provide a downloadable link.

Another AI agent, Codex, has full access to the actual application repository and will integrate your package.

## 2. Reference repositories

Current authoritative application:

https://github.com/vipulahire1357-png/ABB_PanelSight_Django.git

Previous PanelSight implementation:

https://github.com/vipulahire1357-png/ABB_PanelSight.git

Analyze the latest main branches before development.

From the current application, specifically inspect:

- `docs/ARCHITECTURE.md`
- `docs/IMAGE_ACQUISITION_CONTRACT.md`
- `docs/INFERENCE_OPTIMIZATION_STRATEGY.md`
- `docs/PHASE_02_IMPLEMENTATION_REPORT.md`
- `common/image_acquisition/contracts.py`
- `common/image_acquisition/coordinates.py`
- `common/image_acquisition/services.py`
- `panelsight/settings/`
- `.env.example`
- `requirements.txt`

From the previous PanelSight, thoroughly analyze:

- `inspection_engine/`
- `tests/engine/`
- `tests/test_abby_client.py`
- `tests/test_engine.py`
- `tests/test_coordinates.py`
- `tests/test_validation.py`
- `validation/`
- `PHASE_1_ENGINE_INTEGRATION_REPORT.md`

Reuse proven engineering components where appropriate. Do not blindly copy the previous engine, its obsolete application dependencies or its unnecessary complexity.

## 3. Fundamental design principle

AI for perception.

Mathematics and programming for deterministic processing.

Humans for ambiguity resolution.

The Common Inspection Engine must perform perception only. It must not determine whether a physical panel passes or fails quality inspection.

There must be exactly one Common Inspection Engine, subsequently shared by:

1. Golden Reference generation.
2. Device inspection.

Both workflows must use the same perception contracts, processing pipeline and coordinate conventions.

## 4. Engine input

The engine accepts:

- Validated cropped image bytes.
- Phase 2 acquisition metadata.
- Image identity and SHA-256.
- Explicit inference options.
- Optional application-provided opaque request context.

The current Phase 2 contract is `AcquisitionOutput`, schema version `1.0`.

The application obtains it using:

```python
prepared_output(user, acquisition_id)
image_file(user, acquisition_id, "crop")
```

These are Django application services. Your standalone engine must not depend directly on Django, Django models, HTTP requests, sessions or users.

Provide an adapter contract describing how Codex should convert `AcquisitionOutput` and verified PNG bytes into the engine's typed input.

Validate that:

- The acquisition schema version is supported.
- The image is prepared.
- The crop dimensions match the decoded image.
- The SHA-256 matches the exact input bytes.
- The image is within configured safety limits.

Reject invalid or tampered input before making any paid inference request.

Do not repeat Phase 2 image acquisition functionality.

## 5. Required perception functionality

Given a cropped image containing an electrical device and its connected ferrules, identify:

### Device

- Main device bounding box.
- Device ID label bounding box.
- Device ID text obtained through OCR.
- Visibility and observation status.

### Ferrules

For every visible physical ferrule:

- Bounding box.
- Exact visible identifier.
- Upper, lower or unassigned row.
- Observation status.
- Stable observation identifier.
- Position within its row.

Support devices such as:

- VMR.
- Fuse.
- MCB.
- Terminal Block.
- Other configured industrial electrical devices.

Important: Device Name is application-defined metadata, manually configured by the administrator in a future phase.

Do not infer device name, device class or device type using AI.

Device ID OCR is distinct from Device Name.

Example:

- Device Name: VMR — supplied by the application.
- Device ID: BAR1 — extracted from the image.
- Ferrule ID: -BAR1-15 — extracted from the image.

Do not confuse manufacturer branding, terminal numbers or unrelated printed text with actual device IDs or ferrule labels.

Preserve exact case, punctuation, hyphens, prefixes and suffixes.

Never invent characters or infer unreadable identifiers from naming patterns.

Use null for unreadable text and retain explicit uncertainty.

## 6. Structured output contract

Develop a versioned, typed perception schema using Pydantic.

The application-facing result must include:

- Schema version.
- Request ID.
- Acquisition ID.
- Source and crop hashes.
- Image dimensions.
- Coordinate conventions.
- Device bounding box.
- Device ID observation.
- Upper ferrule observations.
- Lower ferrule observations.
- Unassigned observations.
- Visibility and row-state information.
- Processing status.
- Validation issues.
- Verification records.
- Provider and model provenance.
- Prompt version.
- Processing metrics.
- Error information.

An illustrative compact representation is:

```json
{
  "schema_version": "panelsight.perception.v1",
  "acquisition_id": "UUID",
  "cropped_sha256": "SHA256",
  "status": "complete",
  "device": {
    "bbox": [120, 180, 750, 950],
    "device_id": {
      "text": "BAR1",
      "bbox": [220, 350, 390, 410],
      "status": "ok"
    }
  },
  "ferrules": {
    "upper": [],
    "lower": [
      {
        "observation_id": "f001",
        "text": "-BAR1-15",
        "bbox": [590, 980, 680, 1040],
        "row": "lower",
        "position": 1,
        "status": "ok"
      }
    ],
    "unassigned": []
  },
  "issues": []
}
```

This example is illustrative, not a replacement for the complete validated schema.

Explicitly distinguish provider response schemas from the authoritative application-facing schema.

Supported processing statuses must distinguish:

- Successful extraction.
- Partial extraction.
- Review required.
- Processing error.

Do not output PASS or FAIL.

A missing model detection is not proof of a missing physical ferrule.

Explicitly represent row visibility states such as present, empty, partially visible, not visible and unknown.

## 7. Coordinate conventions

The canonical engine coordinate frame is the full-resolution Phase 2 cropped image.

Use:

- Origin: top-left.
- X increases rightward.
- Y increases downward.
- Pixel bounding boxes: xmin, ymin, xmax, ymax.
- Integer coordinates.
- Exclusive right and bottom boundaries.

If the provider uses normalized coordinates in the range 0–1000, isolate that representation within the provider adapter.

Explicitly support provider-specific coordinate ordering, including ymin, xmin, ymax, xmax where applicable.

Convert all returned coordinates deterministically to canonical crop pixels.

Preserve transformations for:

- Provider image resizing.
- Secondary ROI cropping.
- Image padding.
- Targeted verification.
- Mapping observations back to the normalized source image.

Reject invalid, non-finite, inverted or materially out-of-bounds boxes.

Do not silently repair unreliable geometry.

## 8. ABBY provider integration

Use ABBY as the default intended provider.

Analyze the previous implementation of:

- `abby_client.py`
- `config.py`
- `prompts.py`

The reference application's ABBY gateway configuration uses:

- Base URL: `https://api.abby.abb.com`
- Endpoint: `/api/v1/chat/completions`
- Configured model: `gemini-3.8-flash`

Treat these as reference repository defaults, not independently verified live capabilities.

Implement a provider abstraction with a reusable asynchronous ABBY client using HTTPX.

Requirements:

- Configurable endpoint and model.
- Secure API key handling.
- Configurable authentication header and scheme.
- TLS verification.
- Corporate CA bundle support.
- Connection pooling.
- Request timeout.
- Overall operation deadline.
- Rate-limit handling.
- Bounded retries.
- Exponential backoff with jitter.
- Cancellation support.
- Structured response handling.
- Provider usage metrics where reported.
- Redaction of secrets and sensitive content.

Use the existing application's `PANELSIGHT_` configuration namespace through an explicit adapter.

Do not create a competing environment configuration system.

No API key may be required for imports, offline unit tests or application startup.

Do not include real credentials.

Do not automatically fall back to direct Gemini or any external provider. A direct Gemini adapter is out of scope unless separately authorized.

Do not claim support for a provider capability unless verified. Document supported, unverified and unavailable capabilities separately.

## 9. Mandatory inference optimization techniques

All five techniques below are essential design requirements.

### Technique 1 — Tight ROI cropping

Use the lossless Phase 2 device crop for primary inference instead of full-panel images.

For uncertain observations, extract smaller secondary ROIs around:

- Device ID labels.
- Individual ferrules.
- Terminal rows.
- Suspected ambiguous observations.

Preserve enough surrounding context to establish the correct physical association.

Avoid unnecessary resizing that destroys OCR information.

Maintain all coordinate transformations.

Use configurable outbound image resolution and encoding settings, with benchmarkable alternatives.

Measure accuracy, request size, latency and reported token consumption. Do not assume token savings are proportional to pixel reduction.

### Technique 2 — Set-of-Mark visual prompting

Implement a reusable OpenCV overlay generator.

Generate thin numbered bounding boxes such as [1], [2] and [3] around relevant observations.

Each numbered marker must map deterministically to a stable observation identifier.

Requirements:

- Generate separate derivative images.
- Preserve original crop bytes.
- Avoid placing markers over ferrule text.
- Keep marker labels readable.
- Prevent ambiguous target numbering.
- Validate marker-to-observation mapping.

Use targeted prompts that reference the exact marker number.

For example:

Read the identifier physically visible inside box [3]. Return only the observed value and legibility status. Do not infer missing characters.

Use Set-of-Mark primarily for targeted verification after primary localization, not as a substitute for initial object detection.

### Technique 3 — Prompt and context caching

Implement version-controlled static prompt prefixes containing:

- Inspection rules.
- Observation definitions.
- OCR constraints.
- Coordinate conventions.
- Structured output requirements.

Keep static instructions before dynamic request content where compatible with provider behavior.

Support provider implicit caching metrics when reported.

Enable explicit context caching only when the configured gateway demonstrably supports it.

Implement a separate scoped application-level inference cache with:

- SHA-256-based keys.
- Prompt and schema versions.
- Model and provider identity.
- Preprocessing configuration.
- Operation type.
- Verification configuration.
- Authorization scope.
- Configurable TTL.
- Bounded storage.

Do not share cached results across unauthorized scopes.

Do not cache transient failures as successful observations.

Golden Reference JSON must not be included in primary OCR extraction. Expected answers can bias the observed reading.

Reference-aware caching will be relevant to future comparison and targeted verification workflows, subject to approval.

Provide an explicit cache bypass for controlled reanalysis.

### Technique 4 — Strict structured outputs and minimal thinking

Request compact machine-readable responses.

Use `response_schema` for providers that support it or the verified ABBY gateway equivalent.

Prefer strict JSON Schema when supported.

Provide capability-aware handling for gateways that support only JSON-object mode.

Independently validate all provider responses using Pydantic.

Reject or explicitly flag:

- Invalid JSON.
- Duplicate JSON keys.
- Missing required fields.
- Wrong field types.
- Unexpected fields.
- NaN and infinity.
- Invalid coordinates.
- Truncated responses.
- Provider refusals.
- Contradictory statuses.

Keep prompts concise and avoid requests for unnecessary explanatory reasoning.

Use minimal reasoning or thinking controls only when supported by the configured provider and model.

Do not send unsupported provider parameters speculatively.

### Technique 5 — Bounded asynchronous concurrency

Support concurrent processing of:

- Independent device images.
- Independent uncertain ferrule crops.
- Independent targeted OCR requests.

Use `asyncio` and a shared reusable provider client.

Implement:

- One shared concurrency limit across request paths.
- Configurable maximum concurrent requests.
- Per-device and per-operation request budgets.
- Overall deadlines.
- Rate-limit-aware scheduling.
- Cancellation.
- In-flight duplicate request protection.
- Backpressure.
- Deterministic association of outputs with originating images and targets.

Do not create unbounded tasks or load unnecessary full-resolution images simultaneously.

Prevent retry multiplication across transport, verification and orchestration layers.

Handle ambiguous request outcomes conservatively. A timed-out paid request may already have been processed.

Distinguish process-local deduplication from durable idempotency, which Codex must incorporate into future application workflows.

## 10. Targeted OCR and uncertainty verification

Implement optional targeted verification for:

- Unreadable text.
- Ambiguous characters.
- Incomplete OCR.
- Uncertain spatial associations.
- Suspicious duplicate observations.
- Partially visible ferrules.

The future decision engine may invoke a separate physical-presence verification operation.

Presence verification must distinguish:

- Visibly present.
- Visibly absent within a sufficiently visible region.
- Uncertain.
- Not assessable.

Do not infer confirmed absence from primary model non-detection.

Preserve original and verification observations separately.

Never silently replace conflicting OCR values.

Use evidence provenance and disagreement flags.

Targeted paid verification must be disabled by default until explicitly enabled and budgeted.

## 11. Annotated image generation

Generate an OpenCV-annotated representation showing:

- Device bounding box.
- Device ID bounding box and readable label.
- Upper ferrule bounding boxes.
- Lower ferrule bounding boxes.
- Observation identifiers.
- Uncertainty indicators.

Use legible, consistent colors and labels.

Annotated images are derivative artifacts. Preserve the original image.

Do not draw PASS/FAIL verdicts.

## 12. Recommended package architecture

```text
inspection_engine/
├── __init__.py
├── engine.py
├── contracts.py
├── schemas.py
├── config.py
├── exceptions.py
├── providers/
│   ├── base.py
│   └── abby.py
├── prompts/
├── preprocessing.py
├── coordinates.py
├── validation.py
├── annotation.py
├── set_of_mark.py
├── targeted_ocr.py
├── presence.py
├── verification.py
├── cache.py
├── orchestration.py
├── metrics.py
├── redaction.py
└── cli.py
```

Adjust the structure only where technically justified.

Provide a small, stable public interface with:

- Asynchronous single-image inspection.
- Synchronous inspection wrapper.
- Asynchronous batch inspection.
- Targeted verification.
- Typed inspection result.
- Annotated image output.
- Explicit lifecycle management.

Document the exact interface in `INTEGRATION.md`.

Avoid unnecessary dependency injection frameworks, agent frameworks and architecture layers.

## 13. Tests and performance evaluation

Provide comprehensive offline tests with synthetic images and mocked provider responses.

Test:

- Phase 2 acquisition contract compatibility.
- Hash and dimensions validation.
- Provider request payloads.
- Coordinate transformations.
- OCR text preservation.
- Invalid and malformed JSON.
- Duplicate keys.
- Missing and partial observations.
- Multiple device detection.
- Row classification.
- Uncertainty handling.
- Numbered overlay mapping.
- Targeted OCR.
- Cache correctness and scope isolation.
- Timeout and cancellation.
- HTTP error handling.
- Rate limits and retries.
- Duplicate request protection.
- Concurrency limits.
- Token and latency metrics.
- Secret redaction.
- Original image immutability.

Provide a standalone benchmark and evaluation harness that can compare:

- Primary inference only.
- Primary inference with selective targeted verification.
- Different ROI sizes and outbound image resolutions.
- Verification with and without Set-of-Mark overlays.
- Cached and uncached processing.
- Sequential and bounded concurrent processing.

Report actual measurements from executed offline tests.

Live inference tests must be opt-in and require explicit authorization and locally supplied credentials.

Do not fabricate live accuracy, cost, latency or token consumption results.

## 14. Strict scope

Do not implement:

- Django authentication.
- Camera capture.
- Browser cropping.
- Project or device management.
- Golden Reference persistence.
- Panel submission.
- Comparison Engine.
- PASS or FAIL logic.
- Inspection history.
- Application UI changes.

Focus exclusively on the Common Inspection Engine and its integration contract.

## 15. Mandatory downloadable ZIP deliverable

Create the actual ZIP file:

`ABB_PanelSight_Phase_03_Inspection_Engine.zip`

The ZIP must contain:

```text
ABB_PanelSight_Phase_03/
├── inspection_engine/
├── tests/
│   └── inspection_engine/
├── validation/
├── examples/
├── INTEGRATION.md
├── ENGINE_CONTRACT.md
├── PROVIDER_CAPABILITIES.md
├── OPTIMIZATION_REPORT.md
├── TEST_REPORT.md
├── FILE_MANIFEST.md
├── README.md
└── requirements-phase3.txt
```

The integration document must include:

1. Repository revisions reviewed.
2. Exact files and directories to integrate.
3. Required dependencies.
4. Public engine interfaces.
5. Phase 2 acquisition adapter example.
6. Environment variable mapping.
7. Expected result schema.
8. Application integration requirements.
9. Testing instructions.
10. Security constraints.
11. Known limitations.
12. Changes required by Codex.
13. Rollback instructions.

Include a file manifest with destination paths and identify all modifications required in the host application.

Do not include `.venv`, API keys, `.env`, private industrial images, databases or unnecessary binary dependencies.

Before packaging:

- Execute the test suite.
- Check Python imports.
- Inspect the package contents.
- Verify that the ZIP opens successfully.
- Ensure the ZIP contains the complete functioning implementation.

At the end of your response, provide a clickable downloadable link to the actual ZIP file.

Do not merely provide code snippets, a proposed folder structure or instructions for me to generate the ZIP myself.

Complete the implementation, testing, documentation and ZIP packaging in this task.