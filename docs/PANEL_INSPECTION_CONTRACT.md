# Panel inspection contract

## Lifecycle and identity

Panel workspaces have server UUIDs, an owner, an active project, a validated Panel ID
and an optimistic revision. Project and Panel ID are fixed for the workspace.
Panel IDs use 1–80 ASCII letters, digits, dots, underscores or hyphens and start
with a letter or digit. Matching is case insensitive within a project.

Prepared devices have independent UUIDs and operation identities. Each binds a
configured device, reference ID and version, contract SHA-256, mandatory flag,
acquisition contract and evidence manifest. Replacement creates a new prepared
identity and retains the superseded evidence. Reassignment and reference
revalidation require an explicit action and a current workspace revision.

Submission freezes the device set and mandatory expectations in a
`PanelInspection` and creates one `DeviceInspection` and initial attempt per
device. A workspace can submit once. The project, normalized Panel ID and
sequence are unique. Sequence 1 is the only supported submission in this phase.
Controlled reinspection can use a future sequence while preserving the original.
Repeated submission of the same workspace returns its existing inspection.

## Processing

Each `DeviceInspectionAttempt` has a UUID, sequence, requester, state, timestamps,
provenance and evidence manifest. States describe queueing and perception.
Completed, partial and review-required attempts retain the validated
`panelsight.perception.v1` result. Technical errors and unknown outcomes require
explicit per-device retry. Unknown outcomes also require a reconciliation note.
No quality verdict is produced.

The reference is pinned at submission. Retirement, replacement or project archival
after submission leaves the historical binding intact. Active reference changes
before submission require explicit revalidation.

## Phase 6 input

Call `apps.inspections.submissions.load_comparison_input(user, panel_id,
device_inspection_id)` at an authorized application boundary. It revalidates
the current account and panel ownership, verifies the pinned historical reference
and both evidence bundles, and returns a `ComparisonInput` dataclass.

| Field | Content |
| --- | --- |
| `metadata` | `panelsight.comparison_input.v1`, panel and device inspection UUIDs, configured device identity and name, pinned reference identity and version, hashes and manifests, attempt identity and provenance, processing and uncertainty states, coordinate conventions |
| `reference_contract` | Verified `panelsight.golden_reference.v1` JSON object |
| `perception` | Validated `PerceptionResult` from the current completed attempt |
| `reference_crop` | Exact verified reference PNG bytes |
| `inspection_crop` | Exact verified inspection PNG bytes |

Boxes use integer crop pixels in `[xmin, ymin, xmax, ymax]` order with exclusive
right and bottom edges. Source offsets are in the contracts. Partial and
review-required inputs retain all uncertainty and issues. The loader rejects
queued, processing, error and unknown attempts.

Phase 6 must establish a separately approved comparison policy, match observations
deterministically, preserve evidence identities and handle uncertain observations
for human review. Any Claude Opus integration needs its own approved provider,
data-transfer, cost, redaction and capability configuration. No Claude requests,
comparison algorithm or quality decisions are implemented here.
