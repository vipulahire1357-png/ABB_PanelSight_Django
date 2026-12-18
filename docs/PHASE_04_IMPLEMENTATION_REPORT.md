# Phase 4 implementation report

## 1. Implementation summary

Inspection Setup now supports ADMIN project and device management, private evidence
promotion, queued Golden Reference generation, human correction and approval,
publication and reference version management. The existing acquisition component
and inspection engine remain the sources of image preparation and perception.

The starting main branch matched the fetched remote at `e050da5`. The initial
regression run returned 263 passed and 1 skipped. The prior PanelSight repository
was reviewed for project, annotation, storage and lifecycle patterns. No code was
pushed or merged, and no branch was created.

## 2. Updated architecture

The Django shell hosts the ADMIN setup page, draft review and reference detail.
Project services manage configured names and eligibility. Reference services own
promotion, durable requests, review revisions, publication and lifecycle actions.
One management-command worker shares the Phase 3 engine with the operator command.
Private evidence is stored under `PANELSIGHT_EVIDENCE_ROOT` with database-recorded
integrity manifests. See [architecture](ARCHITECTURE.md) and
[evidence storage](EVIDENCE_STORAGE.md).

## 3. Files created and modified

Created `apps/projects/models.py`, `services.py` and `migrations/`.
Created `apps/references/` modules `models.py`, `forms.py`, `views.py`,
`evidence.py`, `generation.py`, `review.py`, `publication.py`, `recovery.py`,
`worker.py`, `migrations/` and `management/commands/` with their package initializers.
The commands are `process_reference_jobs` and `reconcile_reference_evidence`.
Created `templates/references/{setup,draft,detail}.html`,
`static/css/reference_setup.css`, `static/js/{reference_setup,reference_review}.js`
and `tests/test_reference_workflow.py`.

Modified `.env.example`, `README.md`, `apps/core/navigation.py`,
`apps/inspections/engine_adapter.py`,
`apps/inspections/management/commands/inspect_acquisition.py`,
`panelsight/settings/base.py`, `panelsight/urls.py`, `static/js/image_acquisition.js`,
`tests/test_acquisitions.py` and `tests/test_browser_acquisition.py`.
Updated architecture, security, optimization and roadmap documentation.
Created this report and the Golden Reference contract, evidence storage guide
and Inspection Setup SOP under `docs/`.

## 4. Database and migrations

The additive `apps/projects/migrations/0001_initial.py` and
`apps/references/migrations/0001_initial.py` create projects, configured devices,
drafts, attempts, references, corrections, review revisions and audit events.
UUIDs, protected relationships and uniqueness constraints preserve identity,
normalized names, request idempotency, per-device versions and a single active
reference. The existing SQLite database was backed up using the SQLite backup
API and checked for integrity and foreign-key violations before migration.
The backup is in `.local/backups/`. The migrations were applied without a reset.
Existing accounts, acquisitions and `.env` were preserved.

## 5. Golden Reference workflow

An ADMIN creates a project and named devices, selects an active device and prepares
a crop with the shared acquisition component. Generation promotes verified evidence
and queues a durable attempt. The worker returns observations for review. The ADMIN
can edit text, boxes and row assignments, add or remove observations, resolve
uncertainties and explicitly confirm empty rows. Review and physical assembly
confirmation precede submission. Local OpenCV annotations are regenerated from
reviewed boxes. New versions can be created from submitted references. Activation
retires the prior active version atomically. Historical evidence remains available.
See the [administrator SOP](INSPECTION_SETUP_SOP.md).

## 6. Engine integration

The worker calls `inspect_acquisition_async` with the promoted, verified setup
acquisition and a shared `InspectionEngine` lifecycle. The adapter uses the existing
typed `panelsight.perception.v1` result and annotated PNG. Configured Device Name
is application metadata. The distinct `panelsight.golden_reference.v1` contract is
described in [Golden Reference contract](GOLDEN_REFERENCE_CONTRACT.md). The original
perception remains separately preserved.

## 7. Inference optimization

The shared engine uses the tight crop, versioned prompts, scoped process-local
cache, typed validation and bounded asynchronous request budgets. Its numbered
OpenCV overlays remain available for explicitly configured targeted verification,
which defaults to disabled. The reference worker disables automatic retries and
uses durable attempt identities. Reanalysis bypasses cache reads. No expected
reference answers enter primary extraction. Gateway caching and unconfirmed
provider options are not enabled. A host-level lock coordinates the worker and
live operator command.

## 8. Security and integrity

All setup and lifecycle operations revalidate ADMIN authorization. Drafts are
owner-scoped, POSTs use CSRF protection, and server-side services resolve acquisition
data. Evidence is private, path-checked, copied byte for byte and verified against
SHA-256 manifests. Publication stages files before atomic rename and preserves
prior active versions on failure. Recovery is available with writers stopped.
Mock providers cannot publish trusted references. Live generation requires explicit
deployment enablement and ABBY credentials. The approved host restriction remains
in place. Audit events and correction history record actor and revision.

The prior reference repository contained an apparent credential in its README.
The gateway owner should revoke or rotate it and remove it from repository history
under the organization's incident procedure. The value is intentionally omitted.

## 9. Verification results

| Check | Result |
| --- | --- |
| Baseline pytest | 263 passed, 1 skipped |
| Final pytest | 288 passed, 1 skipped |
| Django check | Passed |
| Migration drift check | No changes detected |
| Database migration | Applied both new migrations |
| Ruff | Passed |
| Pip dependency check | Passed |
| In-app browser smoke | Passed project, device, crop, generation queue, simulated gateway processing, review, annotation and submission |
| Opt-in Selenium smoke | Headless Chrome failed to start with `DevToolsActivePort` unavailable |
| Physical camera and live ABBY | Not tested |

Automated provider responses were synthetic and no paid requests were made.
These checks do not establish industrial recognition accuracy. A synthetic browser
smoke directory remains under ignored `.local/phase4-smoke-ee54c2f2495a4b0f870b603889880dda`
because recursive cleanup was rejected by the execution policy. It contains test-only
data. The database backup is retained separately.

## 10. PowerShell startup and worker

From the repository root, with the existing virtual environment activated or using
the explicit interpreter below

~~~powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.\.venv\Scripts\python.exe manage.py migrate --noinput
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
~~~

The setup page is available offline. To enable live generation, obtain approval for
image transfer and quota, confirm the gateway configuration, and set the key through
the approved secret store. For local use, follow the secure prompt in
[ABBY configuration](ABBY_CONFIGURATION.md). Set
`$env:PANELSIGHT_REFERENCE_LIVE_ENABLED = 'true'` in both the web and worker shells
before starting their processes. Both processes need the same database, private
evidence root and approved ABBY settings. Run the worker in a second shell

~~~powershell
.\.venv\Scripts\python.exe manage.py process_reference_jobs --status
.\.venv\Scripts\python.exe manage.py process_reference_jobs
~~~

To drain queued work and exit, use

~~~powershell
.\.venv\Scripts\python.exe manage.py process_reference_jobs --once
~~~

Stop the web and worker before applying evidence recovery

~~~powershell
.\.venv\Scripts\python.exe manage.py reconcile_reference_evidence
.\.venv\Scripts\python.exe manage.py reconcile_reference_evidence --apply --writers-stopped
~~~

## 11. Known limitations

The admission lock is single-host and requires all processes to share the same
evidence root. Use distributed coordination before deploying across hosts. Protect
evidence and SQLite with OS permissions and coordinated backups. Filesystem and
database changes are reconciled after interrupted publication. Unknown provider
outcomes require gateway reconciliation before an authorized retry. The live model,
gateway capabilities, physical camera behavior and industrial accuracy remain
unverified in this environment. Browser camera access requires localhost or HTTPS.

## 12. Phase 5 prerequisites

Configure active projects and devices, mandatory flags and a reviewed active
reference per required device. Use `apps.references.publication.active_reference`
to resolve and verify the contract for each selected device. Authorize inspection
access at the calling boundary and bind the exact reference ID and version to the
future inspection. Reuse the acquisition component and shared engine. Retain the
explicit row expectations and canonical crop coordinates. Comparison, verdicts,
panel submission and inspection history remain future work.
