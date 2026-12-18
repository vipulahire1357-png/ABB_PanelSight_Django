# ABB PanelSight

PanelSight is the Phase 1 foundation for an industrial electrical panel inspection application. It provides a Django workspace, role-based access, terminal account management, and operational checks. Inspection and inference workflows are reserved for later phases.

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
.\.venv\Scripts\python.exe scripts\smoke.py
```

The smoke test starts a local HTTP server against a temporary database with temporary accounts. It exercises both roles and removes its own temporary files on completion.

## Configuration and deployment

Copy `.env.example` for local development. Set `PANELSIGHT_ENV=production` for a deployment and supply a unique secret, explicit hosts, absolute persistent storage paths and `PANELSIGHT_DEBUG=false`. Review HTTPS, proxy and HSTS settings with the deployment owner. See [deployment notes](deploy/README.md) and [security](docs/SECURITY.md).

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Inference optimization strategy](docs/INFERENCE_OPTIMIZATION_STRATEGY.md)
- [Security](docs/SECURITY.md)
- [Development roadmap](docs/DEVELOPMENT_ROADMAP.md)
- [Phase 1 implementation report](docs/PHASE_01_IMPLEMENTATION_REPORT.md)
