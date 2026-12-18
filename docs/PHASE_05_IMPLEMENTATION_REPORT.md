# Phase 5 implementation report

## 1. Implementation summary

The Inspection page supports owner-scoped multi-device preparation, explicit
panel submission, durable perception jobs and live progress. Reference versions
and mandatory expectations are pinned at submission. Individual failed jobs
can be retried with reconciliation for unknown outcomes. Quality decisions and
the results and history interfaces remain future work.

The initial local and fetched main revisions matched at `d1e2c4c`. The Phase 4
baseline returned 288 passed and 1 skipped. The previous repository's panel
workspace, processing and inspection services were reviewed. Their separation of
staging, reference validation and processing informed the design. Its automatic
lease retries were not adopted for ambiguous paid requests.

Reference material includes [panel services](https://github.com/vipulahire1357-png/ABB_PanelSight/blob/main/webapp/services/panels.py),
[panel views](https://github.com/vipulahire1357-png/ABB_PanelSight/blob/main/webapp/panel_views.py)
and [inspection services](https://github.com/vipulahire1357-png/ABB_PanelSight/blob/main/webapp/services/inspections.py).

## 2. Updated architecture

Django owns authorization, workspaces, reference binding, submission and durable
attempt state. The shared acquisition component prepares each device crop.
`common.private_evidence` stores and verifies immutable bundles.
The standalone engine receives verified crops through the existing adapter.
One unified worker shares the provider, scheduler and cache across reference
and panel jobs. See [architecture](ARCHITECTURE.md) and the
[panel contract](PANEL_INSPECTION_CONTRACT.md).

## 3. Files created and modified

Created `apps/inspections/{models,workspaces,submissions,jobs,worker,recovery,views}.py`,
`apps/inspections/migrations/0001_initial.py` and its package initializer,
and management commands `process_inference_jobs` and `reconcile_panel_evidence`.
Created `common/private_evidence/storage.py` and its initializer,
`templates/inspections/{home,workspace,progress}.html`,
`static/css/panel_inspection.css` and `static/js/panel_inspection.js`.
Created `tests/panel_helpers.py`, `tests/test_panel_workflow.py` and
`validation/panel_benchmark.py`.

Modified the engine adapter, reference evidence compatibility module and worker,
navigation, URL routing, settings, image acquisition JavaScript, acquisition and
browser tests, `.env.example` and README. Updated architecture, evidence storage,
optimization strategy and roadmap documentation. Created this report, the
[operator SOP](INSPECTION_OPERATOR_SOP.md) and the panel contract.

## 4. Database models and migrations

The additive inspection migration creates `PanelWorkspace`, `PreparedDevice`,
`PanelInspection`, `DeviceInspection` and `DeviceInspectionAttempt`.
Protected relationships, unique workspace operations, one ready entry per
workspace device, one submission per workspace, a unique project and normalized
Panel ID and sequence, and one in-flight attempt per device enforce identity.
Submitted content is protected by service and model guards. Sequence 1 is
currently supported. Future reinspection requires a separate authorized workflow.

The existing SQLite database was backed up before migration with the SQLite
backup API. Integrity and foreign-key checks passed. The verified backup is
`.local/backups/pre-phase5-edb9caf3-7a5c-4908-85b6-7b1378ed9436.sqlite3`.
The migration was applied without resetting the database. Existing credentials
and `.env` were preserved.

## 5. Operator workflow

Select an active project, enter a Panel ID and start a workspace. The fixed
workspace identity prevents accidental reassociation. Select each configured
device, prepare its crop and stage it with **Submit**. Staging makes no provider
request. Replace, reassign, revalidate or remove staged images as needed.
Mandatory devices and reference eligibility are checked before **Inspect Panel**.
Submission freezes the bindings and queues independent jobs. Progress polling
and refresh are read-only. Investigate errors and reconcile unknown outcomes
before explicitly retrying a single device.

## 6. Shared worker

`process_inference_jobs` alternates reference and device claims when both
queues have work. It runs up to the configured image limit with one long-lived
engine. The shared scheduler bounds provider requests and applies rate-limit
cooldowns. Database claims and transitions use short transactions. Provider calls
run outside transactions. The legacy `process_reference_jobs` command and
live operator command retain the same host lock. Interrupted work becomes
outcome unknown on restart.

## 7. Inference optimization

The engine receives a tight verified device crop, versioned static prompts and
no expected reference answers. Device-scoped cache keys prevent cross-device
in-flight deduplication. Reattempts bypass cache reads. The existing OpenCV
numbered overlays support optional targeted verification under the shared budget.
Verification defaults to disabled. Typed response validation remains independent
of the provider. Optional structured output and reasoning controls require
confirmed gateway capabilities. Automatic worker retries are disabled.

## 8. Evidence and security

Both roles are checked against the current account. Workspaces, submissions
and evidence are owner-scoped. State changes use CSRF protection. The server
validates device membership, active reference contracts, crop identity and
SHA-256 manifests. Original, normalized and crop bytes survive acquisition
expiry. Attempt bundles retain validated perception, annotation, metrics and
issues. Historical reference evidence remains pinned. Recovery preserves
incomplete bundles and quarantines staging data with writers stopped.
The approved ABBY host remains restricted. Mock providers cannot publish
trusted device perception. Live flags default to false.

## 9. Verification

| Check | Result |
| --- | --- |
| Baseline pytest | 288 passed, 1 skipped |
| Full pytest | 313 passed, 1 skipped in 169.90 seconds |
| Django check | Passed |
| Migration drift | No changes detected |
| Migration | Applied successfully |
| Ruff | Passed |
| Pip dependency check | Passed |
| In-app browser | Synthetic upload, crop, staging, readiness, submission and polled completion passed |
| Opt-in Selenium | Headless Chrome could not start, `DevToolsActivePort` unavailable |
| Physical camera and live ABBY | Not tested |

Automated tests used synthetic images and mocked ABBY HTTP responses. No paid
requests were made. The browser smoke test used an isolated database and evidence
directory under `.local/phase5-smoke-44b1348a-0c5d-492e-996a-5f40fc30d1fe`.
The temporary test server was stopped. These checks establish workflow behavior
and do not establish industrial recognition accuracy.

## 10. Measured performance

The engine-level benchmark used six distinct synthetic crops, a simulated
0.15-second provider latency and concurrency three. One run measured 1.6105
seconds sequentially and 0.5932 seconds concurrently. Both runs made six
simulated requests and sent 8,365,275 total bytes. Maximum in-flight requests
were one and three respectively. Both runs returned six review-required
perceptions. No tokens or live costs were measured.

~~~powershell
.\.venv\Scripts\python.exe -m validation.panel_benchmark --devices 6 --latency 0.15 --concurrency 3 --width 900 --height 1100
~~~

## 11. PowerShell startup

From the repository root, check the installation and start the web application

~~~powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.\.venv\Scripts\python.exe manage.py migrate --noinput
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
~~~

Offline startup leaves live submission disabled. For authorized live use,
confirm the gateway configuration, image transfer and quota first. In each fresh
PowerShell window, use the approved secret store or securely prompt for the key.
The following example starts the web process

~~~powershell
$Secret = Read-Host "ABBY API key" -AsSecureString
try {
    $env:PANELSIGHT_ABBY_API_KEY = [System.Net.NetworkCredential]::new("", $Secret).Password
    $env:PANELSIGHT_INSPECTION_LIVE_ENABLED = "true"
    $env:PANELSIGHT_REFERENCE_LIVE_ENABLED = "true"
    .\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
} finally {
    Remove-Item Env:PANELSIGHT_ABBY_API_KEY -ErrorAction SilentlyContinue
    $Secret.Dispose()
}
~~~

In a second fresh window with the same database, evidence root and approved
gateway settings, start the worker

~~~powershell
$Secret = Read-Host "ABBY API key" -AsSecureString
try {
    $env:PANELSIGHT_ABBY_API_KEY = [System.Net.NetworkCredential]::new("", $Secret).Password
    $env:PANELSIGHT_INSPECTION_LIVE_ENABLED = "true"
    $env:PANELSIGHT_REFERENCE_LIVE_ENABLED = "true"
    .\.venv\Scripts\python.exe manage.py process_inference_jobs --status
    .\.venv\Scripts\python.exe manage.py process_inference_jobs
} finally {
    Remove-Item Env:PANELSIGHT_ABBY_API_KEY -ErrorAction SilentlyContinue
    $Secret.Dispose()
}
~~~

Enable reference generation only when approved. Use `--once` to drain the
enabled queues. Close the fresh shells after stopping the processes.
Stop all web writers and workers before applying evidence recovery

~~~powershell
.\.venv\Scripts\python.exe manage.py reconcile_panel_evidence
.\.venv\Scripts\python.exe manage.py reconcile_panel_evidence --apply --writers-stopped
~~~

## 12. Known limitations

The lock coordinates one host with a shared evidence root. Multi-host deployment
needs distributed admission and storage coordination. SQLite and private files
need coordinated backups and restricted OS permissions. Live gateway
capabilities, physical camera behavior, industrial accuracy and cost remain
unverified. Browser camera access requires localhost or HTTPS. Reinspection,
comparison and final decisions are future work.

## 13. Phase 6 Claude Opus prerequisites

Use `load_comparison_input` for each authorized device inspection. It verifies
the pinned historical reference and the current completed perception and returns
both crops, contracts, hashes, coordinates and provenance. Establish a
versioned comparison policy and explicit handling of uncertain observations.
Any Claude Opus integration requires a separately approved provider configuration,
data-transfer and cost authorization, bounded requests, redaction, validated
outputs and human review policy. Keep source perception and reference evidence
immutable. No Claude integration or comparison logic is active in Phase 5.
