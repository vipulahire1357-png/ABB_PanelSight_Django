# ABB PanelSight

PanelSight provides a Django workspace for industrial electrical panel inspection. Phase 2 adds shared image upload, browser camera capture and precise crop preparation. Phase 3 adds the Common Inspection Engine for device ID and ferrule perception.

## Windows installation

Install Python 3.11 or 3.12, then open PowerShell in this directory.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe -m backend.create_admin
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

Open http://127.0.0.1:8000/. The provisioning command prompts for a username, role, password and confirmation. Use **ADMIN** for an administrator or **INSPECTOR** for an inspector. Passwords must contain at least 14 characters and pass Django validation. Run the command again to create another account.

The first development startup generates a secret in `.local/secret-key` when `PANELSIGHT_DJANGO_SECRET` is empty. Subsequent starts preserve it. Keep `.local`, `.env` and the database private. Environment variables take precedence over `.env`. No inference key is required.

## Account management

```powershell
.\.venv\Scripts\python.exe -m backend.manage_accounts review
.\.venv\Scripts\python.exe -m backend.manage_accounts role username INSPECTOR
.\.venv\Scripts\python.exe -m backend.manage_accounts password username
.\.venv\Scripts\python.exe -m backend.manage_accounts deactivate username
.\.venv\Scripts\python.exe -m backend.manage_accounts activate username
```

These commands require trusted terminal access to the application and database. At least one active administrator with a usable password must remain. Changes to a role, password or activation state invalidate existing sessions.

## Verification

```powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe scripts\smoke.py
.\.venv\Scripts\python.exe -m scripts.benchmark_acquisition
```

The smoke test starts a local HTTP server against a temporary database with temporary accounts. It exercises both roles and removes its own temporary files on completion.

To run the opt-in Chrome workflow test with simulated camera media, install Chrome and run

```powershell
.\.venv\Scripts\python.exe -m pytest -q --browser -m browser
```

Selenium Manager locates a matching driver. The normal test command skips this browser test. See the Phase 2 report for the environment-specific browser results.

## Image preparation

Sign in as ADMIN to open Inspection Setup or as ADMIN or INSPECTOR to open Inspection. Choose or drop a JPEG, PNG or WebP image, or explicitly open the camera on localhost or HTTPS. Draw a crop, adjust its edges or enter exact pixel coordinates, then prepare it. Both pages use the same component. No provider credentials are needed.

Images are temporary and private. Configure limits in `.env` using the values in `.env.example`. The default upload limit is 20 MiB and the decoded limit is 24 million pixels. Run the following command periodically to remove expired acquisitions and their files

```powershell
.\.venv\Scripts\python.exe manage.py cleanup_acquisitions
```

The default expiry is 24 hours. Prepared files must be promoted by a future authorized workflow before expiry if they need durable retention.

## Inspection engine

The engine returns structured observations and a separate annotated PNG. Device Name remains administrator-supplied metadata. No comparison, verdict or inspection history is created.

Prepare an acquisition, then run the offline mock using its owner and UUID.

```powershell
$Owner = Read-Host "Acquisition owner username"
$Acquisition = Read-Host "Prepared acquisition UUID"
.\.venv\Scripts\python.exe manage.py inspect_acquisition --owner $Owner --acquisition $Acquisition --purpose inspection
```

For an ADMIN setup acquisition use `--purpose golden_reference`. Mock observations are synthetic. Live mode requires gateway approval, a securely configured key and explicit flags. See [ABBY configuration](docs/ABBY_CONFIGURATION.md) for the live procedure and private artifact cleanup.

Run the offline benchmark with `python -m validation.benchmark`. The engine also provides offline schema and input checks through `python -m inspection_engine`.

## Configuration and deployment

Copy `.env.example` for local development. Set `PANELSIGHT_ENV=production` for a deployment and supply a unique secret, explicit hosts, absolute persistent storage paths and `PANELSIGHT_DEBUG=false`. Review HTTPS, proxy and HSTS settings with the deployment owner. See [deployment notes](deploy/README.md) and [security](docs/SECURITY.md).

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Inference optimization strategy](docs/INFERENCE_OPTIMIZATION_STRATEGY.md)
- [Image acquisition contract](docs/IMAGE_ACQUISITION_CONTRACT.md)
- [Inspection engine contract](docs/INSPECTION_ENGINE_CONTRACT.md)
- [ABBY configuration](docs/ABBY_CONFIGURATION.md)
- [Phase 3 implementation report](docs/PHASE_03_IMPLEMENTATION_REPORT.md)
- [Phase 2 implementation report](docs/PHASE_02_IMPLEMENTATION_REPORT.md)
- [Security](docs/SECURITY.md)
- [Development roadmap](docs/DEVELOPMENT_ROADMAP.md)
- [Phase 1 implementation report](docs/PHASE_01_IMPLEMENTATION_REPORT.md)
