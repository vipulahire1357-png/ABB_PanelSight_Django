# Architecture

## Image acquisition

`common.image_acquisition` provides independent decoding, coordinate, cropping and quality functions. Its service layer owns authorization, temporary storage and lifecycle operations. `apps.acquisitions` stores owner, purpose, expiry and metadata in Django. Both Inspection Setup and Inspection use the same template, CSS and JavaScript component.

Uploads are decoded and orientation-normalized on the server before the browser displays the crop canvas. Original bytes, a normalized PNG and a cropped PNG are stored separately under the private media root. The crop is immutable after preparation. See the [versioned contract](IMAGE_ACQUISITION_CONTRACT.md) for coordinates and integration.

## Modular monolith

The application runs as one Django deployment using templates, CSS and vanilla JavaScript. Django owns routing, authentication, sessions, CSRF protection, migrations and ORM access. SQLite is the Phase 1 database.

| Module | Responsibility |
| --- | --- |
| `panelsight` | Settings profiles, URL routing, ASGI and WSGI entry points |
| `apps.accounts` | Custom Django user, login throttles, lifecycle services and sign-in views |
| `apps.core` | Workspace navigation, placeholder pages and health endpoints |
| `common.security` | Central capability policy, private responses and log redaction |
| `apps.projects` | Reserved for future project and device boundaries |
| `apps.references` | Reserved for future Golden Reference management |
| `apps.inspections` | Reserved for future inspection orchestration |
| `apps.results` | Reserved for future results and review |
| `apps.history` | Reserved for future administrative history |
| `backend` | Terminal entry points for account provisioning and management |

The reserved modules contain no business models or workflows. Templates share a shell and reusable components. Static assets are local and require no frontend build step.

## Authorization

The role field contains ADMIN, INSPECTOR or an unassigned value. Unassigned and invalid roles receive no capabilities. A shared policy supplies both server-side checks and navigation. The Django admin site and browser account management routes are not exposed.

| Capability | ADMIN | INSPECTOR |
| --- | --- | --- |
| Inspection Setup | Yes | No |
| Inspection | Yes | Yes |
| Inspection Results & Review | Yes | Yes |
| Inspection History | Yes | No |
| Future reference management and final dispositions | Yes | No |

The results page grants access to its placeholder only. Future submission and review operations must add explicit capability and resource checks. Administrative exports and final dispositions require administrator authorization.

## Future engine boundaries

The Common Inspection Engine will accept immutable evidence references and versioned extraction instructions, then return independently validated observations with source coordinates and provenance. It should operate without expected Golden Reference answers during primary extraction.

The Comparison and Decision Engine will accept validated observations, a versioned Golden Reference and an explicit decision policy. It will return traceable differences and proposed dispositions for authorized review. Keep policy decisions separate from image extraction. Neither engine exists in Phase 1.

Future orchestration should own authorization, durable state transitions, evidence storage and idempotency. Engines should receive explicit inputs and return typed, serializable outputs. Provider-specific transport belongs behind a separately reviewed adapter. See the [optimization strategy](INFERENCE_OPTIMIZATION_STRATEGY.md).

## Operational boundaries

The liveness endpoint reports process availability. Readiness queries the account and session tables to detect unavailable or unmigrated databases. Neither endpoint invokes inference providers. Private media and evidence have no public URL mappings.
