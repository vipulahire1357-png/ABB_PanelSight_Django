# Phase 1 implementation report

## 1. Architecture

Implemented a modular Django monolith with SQLite, Django templates, local CSS and vanilla JavaScript. The accounts module owns the custom Django user and lifecycle operations. Core owns navigation, placeholder pages and health checks. The projects, references, inspections, results and history packages reserve future boundaries.

The four workspace routes render a shared shell. ADMIN can access all four. INSPECTOR can access Inspection and Inspection Results & Review. Server-side capability checks enforce the same policy used for navigation.

## 2. Files and modules

- `panelsight/` contains settings profiles, URLs and ASGI and WSGI entry points.
- `apps/accounts/` contains the user and throttle models, migration, authentication views and lifecycle services.
- `apps/core/` contains page definitions, navigation and health views.
- `apps/{projects,references,inspections,results,history}/` contain future module boundaries.
- `common/security/` contains permissions, private response middleware and log redaction.
- `backend/` contains terminal provisioning and account management commands.
- `templates/` and `static/` contain the shared shell, login, components, styles, scripts and reference branding assets.
- `tests/`, `scripts/smoke.py` and `.github/workflows/checks.yml` provide automated verification.
- `docs/`, `deploy/README.md`, the root README, environment example and dependency files document setup and operation.

## 3. Reference review

Reviewed the latest main revisions available during implementation.

| Reference | Revision | Adaptation |
| --- | --- | --- |
| ABB Workforce360 | `234cf1a2f6f4f8d1dc359b762becd0ae445337f3` | Shell, design tokens, responsive navigation, theme patterns, component styling and CI structure. The ABB wordmark is copied from its static assets. |
| Existing PanelSight | `d253e9ab70ed4db2c61ace727331c94051599523` | Django authentication and role policy, terminal provisioning, throttling, account lifecycle, secure settings and health-check patterns. The PanelSight icon is copied from its static assets. |

The existing PanelSight access and authentication modules import inspection, reference and workspace models. Its observability module imports the inference engine. These dependencies were excluded. Workforce360 business logic, SQLAlchemy and authentication were excluded. The foundation implements the required controls against its own models.

## 4. Security controls

Implemented Django password hashing and validation, a 14-character minimum, CSRF protection, database sessions, session version invalidation, server-side role checks, database-backed login throttling and last-active-administrator protection in lifecycle operations.

Production settings require a configured secret, explicit hosts, absolute storage paths and disabled debugging. Secure cookies, HTTPS redirects, configurable HSTS, request-size limits, clickjacking protection, private responses and log redaction are configured. Private storage has no public URL route. See [Security](SECURITY.md) for operational limits.

## 5. Database and migrations

Created and applied `accounts.0001_initial` along with Django auth, contenttypes and sessions migrations. The migration check reported no changes. The isolated HTTP smoke test also migrated a fresh temporary SQLite database.

## 6. Verification results

Executed on Windows with Python 3.11.9 and Django 5.2.20.

| Check | Result |
| --- | --- |
| `python manage.py check` | No issues |
| `python manage.py makemigrations --check --dry-run` | No changes |
| `python manage.py migrate` | Passed |
| `python manage.py showmigrations` | All migrations applied |
| `python -m pytest -q` | 42 passed |
| `python -m ruff check .` | All checks passed |
| Isolated production `check --deploy` | No issues with explicit test-only HTTPS and HSTS settings |
| `python scripts/smoke.py` | Passed on Windows with real HTTP, both roles, logout, static assets, health checks and denied inspector setup access |

An initial test run encountered an inaccessible Windows pytest temporary directory. The configuration tests now use their own isolated temporary directories. A production check initially warned about HSTS preload. The isolated deployment test now explicitly selects the HSTS settings being checked. Production preload remains opt-in.

## 7. Startup

For a fresh installation in PowerShell from the project directory

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe -m backend.create_admin
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

Open http://127.0.0.1:8000/. Create an INSPECTOR by running the provisioning command again.

## 8. Limitations and known issues

- The workspace pages are placeholders. No inspection records, project logic, inference calls or history persistence exist.
- SQLite is appropriate for the requested foundation. Review write concurrency, backup and recovery requirements before a larger deployment.
- The login source bucket uses the direct peer address. Behind a proxy, configure edge rate limiting and account for a shared source bucket.
- Production TLS, a deployment server and organization-specific storage permissions require deployment validation. The GitHub Actions matrix is configured and has not been executed remotely during this work.
- Account safeguards apply through the supplied lifecycle operations. Direct SQL and bulk ORM updates bypass model safeguards.

## 9. Phase 2 prerequisites

Approve project, device and reference contracts, evidence retention and access rules. Define the Common Inspection Engine and Comparison and Decision Engine interfaces, versioning and evaluation criteria. Confirm provider capabilities and confidentiality requirements before enabling inference. The five optimization requirements are recorded in [Inference optimization strategy](INFERENCE_OPTIMIZATION_STRATEGY.md).
