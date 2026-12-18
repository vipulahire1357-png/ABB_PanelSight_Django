# Private evidence storage

`PANELSIGHT_EVIDENCE_ROOT` holds durable evidence. Set it to a protected persistent
directory outside static and acquisition storage. On Windows, restrict NTFS ACLs to
the application and approved operators. The application checks path containment and
rejects symbolic links. OS controls and backups remain essential.

## Layout

~~~text
evidence/
  drafts/<uuid>/       original.bin, normalized.png, crop.png, acquisition.json, manifest.json
  attempts/<uuid>/     perception.json, annotation.png, manifest.json
  references/<uuid>/   original.bin, normalized.png, crop.png, acquisition.json,
                       perception.json, ai-annotation.png, review.json, annotation.png,
                       corrections.json, reference.json, manifest.json
  .staging/            temporary bundles
  .quarantine/         preserved interrupted staging bundles
  .inference.lock      single-host admission lock
~~~

The Phase 2 services verify ownership, purpose, expiry and all three image hashes.
The draft copies exact verified bytes before queueing. An attempt reads the promoted
crop, allowing temporary acquisition cleanup to proceed independently. Publication
copies the immutable evidence and writes the separate reviewed contract and annotation.
Files are written to a unique staging directory, flushed and renamed into place.
Manifests are checked against database-recorded hashes on read. A compromised database
or filesystem administrator can alter both records and files, so keep independent,
protected backups.

Only authorized Django views serve evidence. Original files are downloaded as
attachments. There are no public media or evidence URL mappings. Drafts are scoped to
their administrator owner. Submitted references are available to authorized
administrators, including historical versions.

## Recovery

Stop all web writers and the worker before applying recovery. Inspect first.

~~~powershell
.\.venv\Scripts\python.exe manage.py reconcile_reference_evidence
.\.venv\Scripts\python.exe manage.py reconcile_reference_evidence --apply --writers-stopped
.\.venv\Scripts\python.exe manage.py process_reference_jobs --status
~~~

Complete promoted bundles are recovered. Incomplete drafts are marked discarded.
Complete pending publications are verified and finalized when their project and
device remain eligible. Incomplete publications are marked failed and the prior
active version remains available. Staging directories are moved to quarantine.
No published evidence is deleted. Investigate quarantined data under the approved
retention policy.

When a worker restarts, interrupted processing attempts become outcome unknown.
Reconcile them with the gateway owner before authorizing a new attempt. Recovery
never makes an inference request.

Back up SQLite consistently and include the matching evidence and private media
directories. Stop writers for a coordinated backup or use the organization's approved
snapshot procedure. Restore to separate protected paths and verify hashes before
switching the application to restored data.

## Panel evidence

The shared store also uses `inspection-staged/<prepared UUID>/` for original,
normalized and cropped images plus the acquisition contract, and
`inspection-attempts/<attempt UUID>/` for perception JSON, annotation PNG,
metrics and issues. Both include a manifest checked against the database.
Submitted device records retain the exact staged manifest and pinned reference.
Replacement and removal retain prior bundles. Temporary acquisition cleanup
cannot invalidate these copies.

Stop web writers and workers before running
`python manage.py reconcile_panel_evidence --apply --writers-stopped`.
The dry run omits `--apply`. Complete, still-current promotions can be recovered;
incomplete or stale promotions are marked abandoned and retained. Interrupted
staging directories are quarantined. Worker restart marks interrupted inference
attempts unknown for operator reconciliation. Back up the database and all
evidence categories together.
