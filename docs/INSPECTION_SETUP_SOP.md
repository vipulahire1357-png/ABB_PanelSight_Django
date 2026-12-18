# Inspection Setup SOP

## Prepare

1. Sign in with an active ADMIN account.
2. Create a project with a unique name and optional description.
3. Select the project and create configured Device Names. Use distinct names such as
   VMR-1 and VMR-2 for separate physical devices. Set the mandatory flag as required.
4. Select the configured device. The page displays the signed-in administrator.
5. Enter an optional description. Upload an image or open the camera on localhost
   or HTTPS. Select the device ROI with the shared crosshair tool, inspect the crop
   preview and confirm it.

## Generate and review

1. Confirm that ABBY image transfer and quota are approved and the worker is running.
2. Select **Generate Golden Reference** once. The page shows the durable job state.
   Refreshing the page never requests inference.
3. Review the original crop, AI annotation, observations and issues. Select a box
   and drag on the crop or enter canonical pixel coordinates. Correct text, move
   observations between rows, add missing observations and remove incorrect ones.
4. Confirm the device count and each physical row. Mark a row empty only after
   checking the actual device. Explain each uncertainty and enter a reason for
   corrections. Save corrections to regenerate the reviewed annotation locally.
5. Select **Confirm review** after checking the physical device. Confirm the correctly
   assembled device and select **Submit Golden Reference**.

The source AI result remains intact. If a stale tab reports a conflict, reload and
review the latest revision before editing again. A failed generation preserves earlier
attempts. An unknown outcome requires reconciliation with the gateway owner and
explicit acknowledgement before another paid request.

## Manage

Use the submitted table to filter and search. Open a reference to preview its evidence,
create a new version, retire it or reactivate an eligible version. A new version
starts with the reviewed content and requires fresh confirmation. Archiving a project
removes it from operational selections and retains all references. Select **Include
historical** to view archived projects and retired references or to reactivate a project.
Device settings allow deactivation and mandatory-status changes.

## Deployment and worker

Use a protected evidence root and database. For local development, obtain approval
for ABBY image transfer and cost, then paste the key into
`PANELSIGHT_ABBY_API_KEY` in `.env`. Leave the reference flag at `auto` or absent.
The shared worker starts when an operator queues a generation. Resume interrupted
queued work using **Resume local worker**. Production uses a separately managed
worker and explicit workflow flags.

~~~powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.\.venv\Scripts\python.exe manage.py migrate --plan
.\.venv\Scripts\python.exe manage.py migrate --noinput
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
~~~

For separately managed workers with the same configuration

~~~powershell
.\.venv\Scripts\python.exe manage.py process_reference_jobs --status
.\.venv\Scripts\python.exe manage.py process_reference_jobs
# Drain currently queued requests and exit
.\.venv\Scripts\python.exe manage.py process_reference_jobs --once
~~~

The worker uses the configured concurrency limits. Configured targeted verification may make
additional paid calls and is disabled by default. Stop with Ctrl+C. A process
interruption after dispatch leaves an unknown outcome for reconciliation.
