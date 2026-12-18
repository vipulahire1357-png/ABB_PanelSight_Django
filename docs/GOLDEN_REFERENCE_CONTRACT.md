# Golden Reference contract

The published JSON schema identifier is `panelsight.golden_reference.v1`. The original
`panelsight.perception.v1` result remains a separate artifact. Device Name comes from
`ConfiguredDevice` and is never inferred by the engine.

## Published content

| Field | Meaning |
| --- | --- |
| `reference_id`, `schema_version`, `version` | Immutable UUID, schema and increasing device version |
| `project_id`, `configured_device_id`, `device_name` | Project and configured device identity, with the submitted name |
| `administrator`, `description`, `created_at`, `submitted_at` | Authenticated submitter, draft description and timestamps |
| `based_on_reference_id` | Prior reference when a version was created from one |
| `acquisition` | Complete Phase 2 contract, image identities, hashes, dimensions, crop and orientation |
| `device_bbox`, `device_id` | Reviewed device bounds and Device ID observation with identity, text and bounds |
| `ferrules` | Reviewed observations with stable ID, text, bounds, row and one-based position |
| `row_expectations` | Explicitly confirmed `present` or `empty` for each upper and lower row |
| `resolutions`, `corrections` | Human explanations and revision-scoped correction history |
| `source_perception`, `provenance` | Attempt and request identity, original JSON hash, schema, model and prompt provenance |
| `evidence_manifest` | SHA-256 and byte counts for the evidence files accompanying the contract |

All boxes use integer crop pixels `[xmin, ymin, xmax, ymax]` with exclusive right and
bottom edges. Upper and lower positions are assigned independently by center X, then
center Y, then stable observation ID for ties. OCR text never determines position.
The acquisition crop offset maps boxes to the normalized source frame.

## Review and lifecycle

Drafts move through promotion, preparation, queueing, processing and review. A confirmed
review becomes ready for submission. Submission reserves a version, publishes evidence
and atomically retires the previous active version. Failed publication preserves the
old active version and the failed reservation. Version numbers increase and can have
gaps after failures. Submitted content is immutable. Retirement and activation change
only lifecycle state and retain all evidence.

Every correction records observation identity, old and new values, reason, actor,
timestamp, draft revision and source attempt. Review revisions are checked on save.
Missing detections require physical review. Each row must explicitly be marked
present or empty. Unassigned observations, missing required text or bounds, conflicting
spatial associations, unresolved issues and unconfirmed device counts block submission.

## Future consumers

Phase 5 can use `apps.references.publication.active_reference(project_id, device_id)`
to obtain the active database record and integrity-verified contract for an active
project and device. The calling workflow must authorize its user and bind the exact
reference UUID and version to each future inspection. Historical references remain
available for authorized historical reads through `verified_reference`.

Phase 6 can compare reviewed reference observations and explicit row expectations with
the future inspection perception contract. It must apply its own deterministic
matching and decision policy. Device Name is configured metadata, and missing
perception detections alone do not establish physical absence.
