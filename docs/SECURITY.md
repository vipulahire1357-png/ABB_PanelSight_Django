# Security

## Authentication and authorization

Django provides password hashing, authentication, database-backed sessions and CSRF protection. The application requires a role for sign-in and checks capabilities on every protected page. Missing or invalid roles fail closed. Login and logout rotate or remove session state through Django. Logout accepts POST with CSRF protection.

Passwords are validated with Django’s similarity, minimum-length, common-password and numeric-password validators. Terminal provisioning uses a non-echoing password prompt and confirmation. The application has no browser account management or Django admin route.

Lifecycle operations use a SQLite write transaction to protect the last active administrator with a usable password. Role, password and activation changes rotate the account’s session version. Django checks the resulting session hash on each authenticated request. Use the provided lifecycle commands for changes. Direct SQL and bulk ORM updates bypass model safeguards.

## Login throttling

Failed attempts are tracked in the database using keyed hashes of the account name and source address. Five account failures or twenty source failures within ten minutes trigger a five-minute cooldown. A successful sign-in clears the account counter. The source counter remains in place to limit distributed account guessing from one source. Storage failures reject sign-in.

The source address is the direct peer address. Behind a reverse proxy, requests may share a source bucket. Configure additional rate limiting at the trusted edge. The application does not trust arbitrary forwarded client addresses.

## Configuration and storage

Development generates a local secret only when no secret is configured. Protect the secret file, environment and database with operating-system access controls. Production requires a strong configured secret, explicit hosts, absolute storage paths and debug disabled. Keep credentials in a deployment secret store and rotate them under the organization’s procedures.

Production enables secure cookies, HTTPS redirection and clickjacking protection. Configure TLS at the deployment boundary. Enable proxy SSL-header trust only when a trusted proxy strips client-supplied values and sets the header itself. HSTS subdomain coverage and preload are opt-in and require review of the affected domains.

Django ORM queries and template autoescaping protect normal data access and rendering. The application limits declared request sizes and Django limits non-file request data. Configure matching body limits at the TLS proxy to cover streamed requests and server buffering. Private media and evidence are outside the public URL configuration. Logging redacts configured secrets, common credential fields and URL query strings. Avoid logging private evidence or arbitrary request bodies.

Image upload routes have a separate authorized limit. A Django upload handler counts actual file bytes, and decoding checks format, dimensions, frame count and Pillow decompression limits. The application preserves original bytes and writes derivatives atomically without overwriting existing files. Image reads check owner, purpose, role, expiry and SHA-256. Schedule the expiry cleanup command and protect the private media root with OS access controls.

Inspection Setup rechecks the current ADMIN role and draft ownership. Reference
evidence is privately stored with database-recorded manifests. Restrict the evidence
root with NTFS ACLs or equivalent controls. The single-host worker lock, durable
attempt state and explicit reconciliation protect against accidental repeated requests.
Development enables live workflows when an approved ABBY key is configured and
the workflow flag is `auto`. Requests require explicit operator submission.
Production defaults to disabled and requires explicit enablement.

## Operations

Restrict access to terminal commands, database files, backups, logs and private storage. Back up SQLite consistently using an approved procedure and test recovery. Use a production WSGI or ASGI server behind TLS. Run deployment checks with isolated or approved configuration before release.
