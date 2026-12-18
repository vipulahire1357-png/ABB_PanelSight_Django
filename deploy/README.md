# Deployment notes

Use a supported production WSGI or ASGI server with `panelsight.wsgi:application` or `panelsight.asgi:application`. The Django development server is for local use. Terminate TLS at a trusted server and restrict direct access to the application.

Set production environment values through the deployment secret manager. Supply `PANELSIGHT_ENV=production`, `PANELSIGHT_DEBUG=false`, a unique `PANELSIGHT_DJANGO_SECRET`, explicit `PANELSIGHT_ALLOWED_HOSTS`, and absolute `PANELSIGHT_DATABASE_PATH`, `PANELSIGHT_MEDIA_ROOT` and `PANELSIGHT_EVIDENCE_ROOT` paths. Create the parent directories with restricted permissions.

Serve `STATIC_ROOT` after running `python manage.py collectstatic --noinput`. Keep media and evidence private. Run migrations against the intended database after taking a consistent backup. Provision accounts through the terminal.

Configure `PANELSIGHT_CSRF_TRUSTED_ORIGINS` only for approved HTTPS origins when needed. Set `PANELSIGHT_TRUST_PROXY_SSL_HEADER=true` only if the trusted proxy replaces the incoming forwarded-protocol header. Configure edge rate limits and account for the shared proxy address in application throttling.

Set `PANELSIGHT_HSTS_SECONDS` according to the TLS rollout plan. Enable `PANELSIGHT_HSTS_INCLUDE_SUBDOMAINS` and `PANELSIGHT_HSTS_PRELOAD` only after reviewing domain ownership and long-term HTTPS support. Django deployment checks may warn when these opt-in settings are disabled.

Run `python manage.py check --deploy` and review all warnings. Monitor `/health/live/` and `/health/ready/` over the configured HTTPS endpoint. Readiness requires migrated account, session and acquisition tables and never contacts a paid service.

## Image uploads

Set proxy body limits to match the application. With the defaults, allow 21 MiB for the two upload routes, including multipart overhead, and retain the 2 MiB limit elsewhere. For example, an Nginx location matching `^/image-acquisitions/(setup|inspection)/upload/$` can set `client_max_body_size 21m` and proxy to the application. Keep the normal location at `client_max_body_size 2m`. Adjust both when changing the application limits.

Bound concurrent upload requests and memory at the server and proxy. Decoded images and lossless PNG encoding can consume substantially more memory than the upload. Keep private media outside all static and proxy-served directories. Restrict access to the service account and schedule `python manage.py cleanup_acquisitions` to remove expired temporary files.
