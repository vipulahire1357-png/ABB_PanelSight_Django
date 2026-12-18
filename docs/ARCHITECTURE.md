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
| `apps.acquisitions` | Owner-scoped temporary image acquisition records |
| `apps.core` | Workspace navigation, placeholder pages and health endpoints |
| `common.security` | Central capability policy, private responses and log redaction |
| `apps.projects` | Project and configured-device lifecycle and selection |
| `apps.references` | Reference drafts, generation queue, review, publication and evidence recovery |
| `apps.inspections` | Panel workspaces, submissions, durable device jobs, progress and verified comparison inputs |
| `common.private_evidence` | Shared private, immutable evidence bundles and integrity checks |
| `inspection_engine` | Standalone perception, verification, provider transport and annotations |
| `apps.results` | Reserved for future results and review |
| `apps.history` | Reserved for future administrative history |
| `backend` | Terminal entry points for account provisioning and management |

Templates share a shell and reusable components. Static assets are local and require no frontend build step. Results and history remain placeholders.

## Authorization

The role field contains ADMIN, INSPECTOR or an unassigned value. Unassigned and invalid roles receive no capabilities. A shared policy supplies both server-side checks and navigation. The Django admin site and browser account management routes are not exposed.

| Capability | ADMIN | INSPECTOR |
| --- | --- | --- |
| Inspection Setup | Yes | No |
| Inspection | Yes | Yes |
| Inspection Results & Review | Yes | Yes |
| Inspection History | Yes | No |
| Future reference management and final dispositions | Yes | No |

The results page grants access to its placeholder only. Panel workspaces and submissions
are owner-scoped for both roles. Administrative exports and final dispositions remain future work.

## Perception boundary

The Common Inspection Engine accepts a verified Phase 2 crop and returns validated observations, source coordinates, provenance and metrics. The Django adapter checks ownership, purpose, expiry and image integrity before invoking it. The adapter returns a separate annotated PNG. Primary extraction receives no expected reference answers. See the [engine contract](INSPECTION_ENGINE_CONTRACT.md).

The future Comparison and Decision Engine will accept validated observations, a versioned Golden Reference and an explicit decision policy. It will return traceable differences and proposed dispositions for authorized review.

Inspection Setup owns durable draft transitions and private evidence promotion. The generation worker and live operator command share a single-host admission lock. See the [evidence guide](EVIDENCE_STORAGE.md), [reference contract](GOLDEN_REFERENCE_CONTRACT.md), [optimization strategy](INFERENCE_OPTIMIZATION_STRATEGY.md) and [ABBY configuration](ABBY_CONFIGURATION.md).

## Panel inspection

An immutable project and Panel ID identify each operator-owned workspace. Prepared
images are promoted into private storage and bound to verified active references.
Submission rechecks readiness, snapshots mandatory devices and reference versions,
and creates device attempts in one short transaction. The unified worker shares one
engine and the existing host lock with the legacy reference command. Device progress
and retries operate on durable attempts. The [panel contract](PANEL_INSPECTION_CONTRACT.md)
defines the verified boundary for Phase 6.

## Operational boundaries

The liveness endpoint reports process availability. Readiness queries the account and session tables to detect unavailable or unmigrated databases. Neither endpoint invokes inference providers. Private media and evidence have no public URL mappings.
