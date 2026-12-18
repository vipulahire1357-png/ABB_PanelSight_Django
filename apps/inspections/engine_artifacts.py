"""Private, write-once artifacts for operator-requested engine tests."""

import json
import os
import stat
import uuid
from pathlib import Path

from django.conf import settings
from django.utils import timezone

ARTIFACT_NAMES = frozenset({"manifest.json", "result.json", "annotation.png", "metrics.json", "issues.json"})


def _root():
    root = Path(settings.EVIDENCE_ROOT).resolve()
    directory = root / "engine-tests"
    if directory.resolve() != directory:
        raise ValueError("Invalid private artifact directory.")
    public = [Path(settings.STATIC_ROOT).resolve(), *(Path(p).resolve() for p in settings.STATICFILES_DIRS)]
    if any(directory.is_relative_to(path) for path in public):
        raise ValueError("Private artifacts cannot be stored in a static directory.")
    return directory


def _write(directory, name, data):
    if name not in ARTIFACT_NAMES:
        raise ValueError("Invalid artifact name.")
    fd = os.open(directory / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")


def store_artifacts(owner, acquisition_id, mode, artifacts):
    root = _root()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt" and stat.S_IMODE(root.stat().st_mode) & 0o077:
        raise ValueError("Private artifact directory permissions are too broad.")
    run_id = uuid.uuid4()
    directory = root / str(run_id)
    directory.mkdir(mode=0o700)
    result = artifacts.result
    manifest = {
        "run_id": str(run_id), "owner_id": str(owner.pk), "acquisition_id": str(acquisition_id),
        "mode": mode, "created_at": timezone.now().isoformat(), "schema_version": result.schema_version,
    }
    try:
        _write(directory, "manifest.json", _json(manifest))
        _write(directory, "result.json", result.model_dump_json(indent=2).encode("utf-8"))
        _write(directory, "annotation.png", artifacts.annotated_png)
        _write(directory, "metrics.json", _json(result.metrics.model_dump(mode="json")))
        _write(directory, "issues.json", _json([issue.model_dump(mode="json") for issue in result.issues]))
    except OSError:
        for path in directory.iterdir():
            if path.name in ARTIFACT_NAMES and not path.is_symlink() and path.is_file():
                path.unlink()
        directory.rmdir()
        raise
    return run_id


def cleanup_artifacts(owner, run_id):
    root = _root()
    directory = root / str(uuid.UUID(str(run_id)))
    if directory.resolve() != directory or not directory.is_dir():
        raise ValueError("Private artifact run not found.")
    files = list(directory.iterdir())
    if any(p.name not in ARTIFACT_NAMES or p.is_symlink() or p.resolve() != p or not p.is_file()
           for p in files):
        raise ValueError("Unexpected entries in private artifact run.")
    manifest_path = directory / "manifest.json"
    with manifest_path.open("rb") as stream:
        raw = stream.read(8193)
    if len(raw) > 8192:
        raise ValueError("Invalid artifact manifest.")
    manifest = json.loads(raw)
    if (not isinstance(manifest, dict) or manifest.get("owner_id") != str(owner.pk)
            or manifest.get("run_id") != str(run_id)):
        raise ValueError("Private artifact run not found.")
    for path in files:
        path.unlink()
    directory.rmdir()
