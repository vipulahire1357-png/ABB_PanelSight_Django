# Inspection operator SOP

## Prepare a panel

1. Sign in as ADMIN or INSPECTOR and open Inspection.
2. Select an active project, enter the physical Panel ID and start a workspace.
   The signed-in account is recorded as inspector. The project and Panel ID
   remain fixed. Start a new workspace to change either.
3. Select a configured Device Name. Only active devices with verified active
   Golden References are available. Missing mandatory references require an
   ADMIN to use Inspection Setup.
4. Upload a photograph or open the camera on localhost or HTTPS. Select the
   device ROI with the shared crop tool, review the preview and select **Submit**.
   This stages the image and makes no inference request.
5. Repeat for each mandatory device and any optional devices. Review warnings
   and the pinned reference version. Preview, replace, reassign or remove a
   staged image as needed. Replacements preserve the previous evidence.
6. If a reference or device configuration changes, explicitly save and
   revalidate its binding. Resolve all missing mandatory devices and issues.

## Submit and monitor

1. Confirm approved ABBY image transfer and quota, live configuration and the
   unified worker are in place. Select **Inspect Panel** and confirm submission.
2. The progress page polls durable device states. Refreshing it never queues
   another request. Perception completion describes processing only.
3. For a technical error, retry the individual device after investigating it.
   Successful devices remain untouched. For an unknown outcome, reconcile the
   request with the gateway owner, record the reconciliation and acknowledge it
   before retrying. Repeated clicks and stale tabs are rejected.
4. Retain the progress URL to revisit the submission. Access is limited to the
   submitting account. Results, comparison and final disposition belong to later phases.

## Deployment

Use the same database and private evidence root for the web process and worker
on one host. Live reference and inspection flags default to false. Obtain
gateway-owner approval before enabling paid operations. Configure the ABBY key
through the approved secret store or the secure prompt in
[ABBY configuration](ABBY_CONFIGURATION.md).

From the repository root, start the web application

~~~powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.\.venv\Scripts\python.exe manage.py migrate --noinput
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
~~~

For local development, paste the approved ABBY key into `.env` and leave the live
workflow flags at `auto` or absent. Start `runserver` normally. The shared worker
starts when an operator submits work. Use **Resume local worker** after an
interrupted session. For separately managed deployments, enable the required
workflows in both environments and start one worker

~~~powershell
.\.venv\Scripts\python.exe manage.py process_inference_jobs --status
.\.venv\Scripts\python.exe manage.py process_inference_jobs
~~~

Use `--once` to drain enabled queues and exit. The legacy
`process_reference_jobs` command remains available for reference-only processing.
All live worker commands share the host lock. Stop with Ctrl+C.

For interrupted evidence promotion, stop web writers and workers first

~~~powershell
.\.venv\Scripts\python.exe manage.py reconcile_panel_evidence
.\.venv\Scripts\python.exe manage.py reconcile_panel_evidence --apply --writers-stopped
~~~

See [evidence storage](EVIDENCE_STORAGE.md) for backup and recovery guidance.
