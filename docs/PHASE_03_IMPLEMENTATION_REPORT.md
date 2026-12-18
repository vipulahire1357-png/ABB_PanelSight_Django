# Phase 3 implementation report

## 1. Outcome

The Common Inspection Engine is integrated with the Django application and the Phase 2 acquisition contract. It returns validated perception results and separate annotated PNGs. Device ID and ferrule OCR are supported. Device Name remains application metadata.

The implementation adds no project or device management, Golden Reference persistence, comparison, verdicts, results UI or inspection history. No migrations or public inference routes were added.

## 2. Package review

The supplied ZIP was extracted into an isolated temporary directory after validating paths, entry types, size limits and compression ratios. The archive contained 65 entries. All 64 files listed in its manifest matched their recorded size and SHA-256 prefix.

Archive SHA-256

```text
09b3918f6d8bf07fbd5da166e44babed9b5b7fb25d52b76488e070d8717ee880
```

The baseline Git working tree was clean. The existing Phase 1 and 2 regression suite returned 76 passed and 1 skipped. The existing database, credentials and user records were preserved.

## 3. Integrated modules

| Location | Responsibility |
| --- | --- |
| `inspection_engine/` | Standalone contracts, prompts, provider transport, validation, geometry, annotation, caching, scheduling and verification |
| `apps/inspections/engine_adapter.py` | Authorized synchronous and asynchronous Django integration |
| `apps/inspections/engine_artifacts.py` | Private write-once operator artifacts and owner-scoped cleanup |
| `apps/inspections/management/commands/inspect_acquisition.py` | Offline mock and explicitly authorized live test command |
| `tests/inspection_engine/` | Contributed offline tests and integration hardening tests |
| `tests/test_inspection_integration.py` | Real Phase 2 acquisition and command integration tests |
| `validation/` | Offline synthetic benchmarking and labelled evaluation tools |

HTTPX and Pydantic were added to `requirements.txt`. The existing `requirements-dev.txt` already includes the runtime requirements. The Windows Python 3.11 environment installed the merged dependencies successfully.

## 4. Integration changes

- Connected the existing Django settings and `PANELSIGHT_` variables to the engine configuration.
- Rechecked the current user, ownership, role, purpose, expiry and prepared state through the Phase 2 services.
- Verified the exact crop bytes and dimensions before inference. Storage races fail closed.
- Added a transaction guard and a shared asynchronous worker interface.
- Restricted the provider to the approved HTTPS host, required TLS, disabled redirects and environment proxies, and bounded streamed responses.
- Gated optional provider parameters on explicit capability confirmation. Removed the standalone paid CLI and replaced the contributed live pytest with a mocked gateway test.
- Bounded verification preparation, request time, retries and request budgets. Added cancellation cleanup and rejected ambiguous marker mappings.
- Scoped cache keys to provider configuration and authorization. Rejected credential echoes and cleared engine-owned caches on close.
- Fixed Windows test cleanup for open acquisition response files.

## 5. Architecture and security

Django owns authentication, authorization, storage and lifecycle state. Phase 2 owns the immutable crop. The standalone engine owns perception, deterministic coordinate conversion and verification. A future workflow can reuse the same adapter for setup and inspection purposes.

The adapter returns a typed `panelsight.perception.v1` result and a separate PNG. Crop hashes and identities are recorded. The operator command stores only private test artifacts under `EVIDENCE_ROOT/engine-tests`. Cleanup requires the owner and run UUID. Restrict the evidence directory with operating-system permissions and NTFS ACLs on Windows.

The command makes no network calls in mock mode. Live mode requires both explicit flags and a configured key. It permits one request with retries and targeted verification disabled. Provider response bodies and credentials are excluded from error messages.

## 6. Optimization review

| Technique | Result |
| --- | --- |
| Tight ROI | Validated crop, recorded resize transforms and nested targeted ROIs |
| Set of Mark | Numbered OpenCV overlays on copies, stable marker mapping and response checks |
| Caching | Versioned prompts, authorization-scoped bounded cache, bypass and invalidation |
| Structured output | Independent Pydantic validation and capability-gated optional parameters |
| Async concurrency | Shared engine limits, bounded preparation, connection reuse, deadlines, cancellation, budgets and in-flight deduplication |

The synthetic benchmark used three 900 × 1100 images and 0.05 seconds of simulated provider latency. Primary sequential processing made 3 requests in 0.5602 seconds. Concurrent processing made 3 requests in 0.1558 seconds with at most 3 in flight. The repeated cached scenario made 3 requests for 6 inspections with 3 cache hits. Targeted verification made 12 requests across 3 images. These measurements describe the local test and simulated latency.

## 7. ABBY capability status

The endpoint, bearer authentication, file image part, JSON object format and response envelope were checked against the [reference client](https://github.com/vipulahire1357-png/ABB_PanelSight/blob/d253e9ab70ed4db2c61ace727331c94051599523/inspection_engine/abby_client.py). The model default matches the [reference configuration](https://github.com/vipulahire1357-png/ABB_PanelSight/blob/d253e9ab70ed4db2c61ace727331c94051599523/inspection_engine/config.py).

Live gateway behavior and model availability remain unverified. Strict JSON Schema, alternative image parts, reasoning effort and temperature require gateway-owner confirmation. Explicit gateway caching is unavailable. No paid request was made.

## 8. Verification

| Check | Result |
| --- | --- |
| Phase 1 and 2 baseline | 76 passed, 1 skipped |
| Django system check | Passed |
| Migration drift check | No changes |
| Full pytest suite | 263 passed, 1 skipped |
| Ruff | Passed |
| Pip dependency check | No broken requirements |
| Isolated HTTP smoke | Passed for ADMIN and INSPECTOR |
| In-app browser smoke | Passed administrator upload and crop preparation, inspection navigation and inspector role restrictions |
| Selenium Chrome workflow | Blocked at Chrome startup with missing DevToolsActivePort. A second isolated Chrome probe also failed to start its renderer |

The automated Chrome workflow remains unverified in this environment. The in-app browser smoke used an isolated temporary database, synthetic credentials and a synthetic image. No physical camera or live ABBY accuracy was tested.

## 9. PowerShell commands

```powershell
$env:PYTEST_DEBUG_TEMPROOT = Join-Path (Get-Location) ".local/pytest-phase3"
New-Item -ItemType Directory -Force -Path $env:PYTEST_DEBUG_TEMPROOT | Out-Null
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe scripts\smoke.py
.\.venv\Scripts\python.exe -m validation.benchmark --images 3 --width 900 --height 1100 --latency 0.05
```

The test temporary root avoids a Windows access error in the system pytest temporary directory.

For an offline test of a prepared acquisition

```powershell
$Owner = Read-Host "Acquisition owner username"
$Acquisition = Read-Host "Prepared acquisition UUID"
.\.venv\Scripts\python.exe manage.py inspect_acquisition --owner $Owner --acquisition $Acquisition --purpose inspection
```

Use `--purpose golden_reference` for an ADMIN setup acquisition. See [ABBY configuration](ABBY_CONFIGURATION.md) for secure key entry, authorized live inference and artifact cleanup.

## 10. Limitations

Synthetic tests establish contract behavior and local performance. Industrial OCR accuracy, live latency, token usage and cost require approved representative evaluation. The cache, request limits and deduplication are local to one engine lifecycle. Verification is disabled by default.

## 11. Phase 4 prerequisites

Define approved evidence retention and access rules, durable request identity and state transitions, reconciliation for ambiguous outcomes, and cross-process quota coordination. Confirm gateway capabilities and data handling with its owner. Establish representative evaluation data and accuracy thresholds. Future Golden Reference workflows should supply Device Name separately and call the same authorized adapter.
