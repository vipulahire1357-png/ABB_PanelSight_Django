# Common Inspection Engine contract

## Boundaries

The Django adapter authorizes the owner and purpose using the current account and Phase 2 services. Setup acquisitions require an ADMIN account and map to `golden_reference`. Inspection acquisitions require ADMIN or INSPECTOR and map to `inspection`. Each account can access only its own acquisitions. The adapter reads the crop, verifies the exact bytes against the prepared SHA-256, and validates the PNG dimensions and limits.

The standalone `inspection_engine` package has no Django dependency. It owns perception, coordinate conversion, optional verification and annotation. Django owns storage and authorization. Device Name remains administrator-supplied application metadata. The engine has no Device Name output field.

## Interfaces

The synchronous Django service `apps.inspections.engine_adapter.inspect_acquisition(user, acquisition_id, *, purpose, engine=None, options=None, request_id=None)` returns `InspectionArtifacts` with a typed `result` and separate `annotated_png` bytes. It rejects calls inside a database transaction.

For an asynchronous worker, start one `InspectionEngine` per event loop and call `inspect_acquisition_async(user, acquisition_id, *, purpose, engine, options=None, request_id=None)`. The worker owns the engine lifecycle. The adapter performs database access before inference and rejects an active transaction in its database thread.

The standalone interface accepts `EngineInput` through `engine_input_from_acquisition(output, png_bytes, *, authorization_scope, request_id=None, options=None)`. Use `async with InspectionEngine(config) as engine` and `await engine.inspect(item)` for shared operation. `inspect_sync` manages a fresh lifecycle for a blocking caller. `inspect_batch` preserves input order. `verify` and `verify_presence` require enabled verification and share the engine's limits. `annotate` returns a separate PNG.

## Input

The input contains the Phase 2 acquisition contract version `1.0`, the exact single-frame crop PNG, a request ID, an authorization scope and typed options. The scope isolates cache entries. The Django adapter derives it from the authenticated owner and purpose. An absent scope disables application caching. Context is never sent to the provider. Expected reference values never enter prompts.

The engine checks prepared status, schema, SHA-256, crop bounds, decoded dimensions, byte and pixel limits before contacting a provider. Invalid input raises `InputValidationError`. Acquisition access and integrity errors retain the Phase 2 exception types.

## Output

`PerceptionResult` uses schema `panelsight.perception.v1` and supports Pydantic JSON serialization. It contains evidence identity, crop dimensions and offsets, coordinate conventions, a device observation with Device ID OCR, upper/lower/unassigned ferrule observations, row states, issues, verification records, provenance and metrics.

Boxes use integer crop pixels in `[xmin, ymin, xmax, ymax]` order with exclusive right and bottom edges. `result.to_source_box(box)` adds the Phase 2 crop offset in the normalized source frame. Provider boxes use the configured convention and a recorded transform through resizing and secondary cropping.

Processing states are `complete`, `partial`, `review_required` and `error`. Missing detections do not establish physical absence. Error results contain a code, retryability and an ambiguous-outcome flag. Verification preserves the primary observation and records independent readings. There is no inspection verdict.

## Evidence and lifecycle

Annotations are derivatives. The crop and original are never modified. The adapter checks result identity before annotation or targeted OCR. The test command stores private artifacts under `EVIDENCE_ROOT/engine-tests/<run UUID>`. The manifest records the owner, acquisition and provider mode. The command can remove a run by its UUID and owner.

The in-memory cache and in-flight deduplication apply within one engine lifecycle. They do not survive restarts. A future workflow needs durable request identity, submission state, ambiguous-outcome reconciliation and approved evidence retention before offering repeated paid operations.
