# Phase 2 implementation report

## 1. Summary

Implemented shared image acquisition for Inspection Setup and Inspection. Operators can upload or capture a photo, select and adjust a rectangular crop, preview it and prepare a lossless image. The server normalizes orientation before presenting the crop frame. Phase 2 remains offline and creates no Golden References, inspection results or history.

## 2. Architecture and files

- `common/image_acquisition/` contains contracts, decoding, validation, coordinates, cropping, quality measurements, storage, upload handling and lifecycle services.
- `apps/acquisitions/` contains the ownership and expiry model, migration, API views and cleanup command.
- `common/security/middleware.py`, settings and URLs enforce scoped upload limits and route authorization.
- The shared `templates/components/image_acquisition.html`, CSS and JavaScript integrate with both workspace pages.
- Tests cover image formats, EXIF, exact pixels, bounds, permissions, integrity, expiry and request limits. A Chrome workflow test is opt-in.
- Dependency files, environment examples, CI, deployment notes and architecture documentation were updated.

## 3. Reference review

Reviewed current application main `7776ca29d8b99204663e33ff0c587c4aa0b8c3ea` and previous PanelSight main `d253e9ab70ed4db2c61ace727331c94051599523`.

- `image_processing.py` informed format checks, EXIF normalization and quality measurements.
- `coordinates.py` informed half-open pixel boxes and coordinate mapping.
- `perception.py` informed lossless cropping. Its engine and provider dependencies were excluded.
- `storage.py` informed containment checks and write-once atomic publication.
- `workflow.js` and `panel_workspace.js` informed pointer-based cropping and interaction patterns. Their project, device and workflow logic was excluded.

The new implementation uses the clean application's authorization and settings. No previous inspection engine or business model is imported.

## 4. Output contract

The frozen `AcquisitionOutput` dataclass and JSON schema version `1.0` include the acquisition ID, method, original and normalized identities and hashes, dimensions, EXIF transform, crop rectangle, crop identity and hash, quality measurements, warnings, status and timestamp. See [Image acquisition contract](IMAGE_ACQUISITION_CONTRACT.md) for field definitions and Phase 3 consumption.

## 5. Security and storage

Only authorized roles can upload to each purpose. Every subsequent access checks owner, role, purpose and expiry. The original is stored unchanged. Normalized and cropped PNGs are separate, write-once derivatives. Files are addressed by server-generated UUIDs, published atomically and checked against SHA-256 before use.

The default image limit is 20 MiB and 24 million decoded pixels. A bounded upload handler counts actual file bytes. The regular request limit remains 2 MiB. The decoder rejects unsupported, malformed and oversized images. Quality thresholds produce advisory warnings. Private media has no public route. Schedule `cleanup_acquisitions` to remove expired temporary data.

## 6. Verification

Executed on Windows with Python 3.11.9, Django 5.2.20, Pillow 12.3.0, NumPy 2.4.6 and OpenCV 4.14.0.

| Check | Result |
| --- | --- |
| Phase 1 baseline before changes | 42 passed |
| `python manage.py check` | Passed |
| `python manage.py makemigrations --check --dry-run` | No changes |
| `python manage.py migrate` | Acquisition migration applied |
| `python -m pytest -q` | 76 passed, 1 browser test skipped by default |
| `python -m ruff check .` | Passed |
| Browser smoke, in-app browser | Passed upload and crop preparation on both pages |
| Browser smoke, simulated camera | Passed capture, retake, close and pointer crop with a test-only simulated stream |
| `python -m pytest -q --browser -m browser` | Failed at Chrome startup, before the test ran. ChromeDriver reported a missing DevToolsActivePort. An Edge startup attempt also failed. |

The in-app browser smoke was performed interactively. The automated Selenium workflow remains unverified in this environment. Physical cameras, real permission prompts and mobile touch interaction still require device testing.

## 7. Performance observations

One local synthetic 4000 × 3000 JPEG run measured 75.7 ms for decoding and normalization, then 64.4 ms for a 1200 × 900 crop, quality measurement and PNG encoding. The input was 737,710 bytes and the crop PNG was 234,553 bytes. This gradient fixture is not representative of industrial photographs. These timings exclude upload, storage, browser rendering and inference.

Quality analysis samples at most 1024 pixels on the longest side. Stored crop pixels retain full resolution. Full-resolution decoding and PNG encoding require additional memory. Benchmark representative images and bound concurrent uploads before production rollout.

## 8. Startup

From a fresh PowerShell session in the project directory

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe -m backend.create_admin
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

Open http://127.0.0.1:8000/. Existing installations need dependency installation and migrations. Camera access requires localhost or an approved HTTPS origin.

## 9. Limitations

Acquisitions are temporary. Cleanup must be scheduled, and production storage permissions, proxy limits and TLS require deployment validation. The default quality thresholds are provisional. Browser capture resolution depends on the device and browser. No physical camera or touch-device test was performed. Remote CI has not been executed during this work.

The SQLite lifecycle uses a writer lock during preparation. Review concurrency, memory and storage capacity under the intended workload.

## 10. Phase 3 integration for Claude Opus

Consume `prepared_output(user, acquisition_id)` and the verified crop from `image_file(user, acquisition_id, "crop")`. The contract and crop frame are documented in [Image acquisition contract](IMAGE_ACQUISITION_CONTRACT.md). Map observations back with `box_to_source` and retain the source hash, crop hash and version.

Define durable evidence promotion, engine input validation and authorization before temporary expiry. Keep numbered overlays as separate derivatives. Provider schema, caching and bounded inference concurrency require later integration and approval. No provider calls are made by Phase 2.
