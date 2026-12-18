"""Private, immutable evidence bundles with atomic publication and hash verification."""

import hashlib
import json
import os
import shutil
import uuid
from pathlib import Path

from django.conf import settings

from common.image_acquisition.services import image_file, prepared_output

FILES = {
    "drafts": {"original.bin", "normalized.png", "crop.png", "acquisition.json"},
    "attempts": {"perception.json", "annotation.png"},
    "references": {"original.bin", "normalized.png", "crop.png", "acquisition.json",
                   "perception.json", "ai-annotation.png", "review.json", "annotation.png",
                   "corrections.json", "reference.json"},
    "inspection-staged": {"original.bin", "normalized.png", "crop.png", "acquisition.json"},
    "inspection-attempts": {"perception.json", "annotation.png", "metrics.json", "issues.json"},
}


class EvidenceError(ValueError):
    pass


def json_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def manifest(files):
    return {name: {"sha256": digest(data), "bytes": len(data)} for name, data in sorted(files.items())}


def root_path():
    root = Path(settings.EVIDENCE_ROOT).absolute()
    if root.resolve() != root:
        raise EvidenceError("Evidence root must not contain symbolic links.")
    for public in (settings.STATIC_ROOT, *settings.STATICFILES_DIRS, settings.MEDIA_ROOT):
        other = Path(public).resolve()
        if root == other or root in other.parents or other in root.parents:
            raise EvidenceError("Evidence storage must be separate from public and acquisition storage.")
    return root


def bundle_path(kind, ident):
    if kind not in FILES:
        raise EvidenceError("Invalid evidence category.")
    try:
        ident = uuid.UUID(str(ident))
    except (ValueError, TypeError, AttributeError):
        raise EvidenceError("Invalid evidence identity.") from None
    root = root_path()
    path = root / kind / str(ident)
    if path.resolve() != path:
        raise EvidenceError("Invalid evidence location.")
    return path


def _limit(name):
    if name.endswith(".json"):
        return 4 * 1024 * 1024
    return max(settings.IMAGE_MAX_BYTES, settings.IMAGE_MAX_PIXELS * 4 + 1024 * 1024)


def _read(path, limit):
    try:
        if path.resolve() != path or not path.is_file():
            raise EvidenceError("Evidence is unavailable.")
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise EvidenceError("Evidence exceeds the configured limit.")
        return data
    except OSError:
        raise EvidenceError("Evidence is unavailable.") from None


def read_bundle(kind, ident, expected):
    if not isinstance(expected, dict) or set(expected) != FILES[kind]:
        raise EvidenceError("Invalid evidence manifest.")
    path = bundle_path(kind, ident)
    if _read(path / "manifest.json", _limit("manifest.json")) != json_bytes(expected):
        raise EvidenceError("Evidence manifest does not match the database.")
    files = {name: _read(path / name, _limit(name)) for name in expected}
    if manifest(files) != expected:
        raise EvidenceError("Evidence integrity verification failed.")
    return files


def read_file(kind, ident, expected, name):
    if not isinstance(expected, dict) or set(expected) != FILES[kind] or name not in expected:
        raise EvidenceError("Invalid evidence manifest.")
    path = bundle_path(kind, ident)
    if _read(path / "manifest.json", _limit("manifest.json")) != json_bytes(expected):
        raise EvidenceError("Evidence manifest does not match the database.")
    data = _read(path / name, _limit(name))
    if manifest({name: data})[name] != expected[name]:
        raise EvidenceError("Evidence integrity verification failed.")
    return data


def write_bundle(kind, ident, files):
    if set(files) != FILES.get(kind) or any(len(data) > _limit(name) for name, data in files.items()):
        raise EvidenceError("Invalid evidence files.")
    expected = manifest(files)
    target = bundle_path(kind, ident)
    root = root_path()
    staging = root / ".staging" / str(uuid.uuid4())
    if staging.resolve() != staging:
        raise EvidenceError("Invalid staging location.")
    try:
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        staging.mkdir(parents=True, mode=0o700)
        for name, data in {**files, "manifest.json": json_bytes(expected)}.items():
            with (staging / name).open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        if target.exists():
            read_bundle(kind, ident, expected)
        else:
            try:
                staging.rename(target)
            except OSError:
                if not target.exists():
                    raise
                read_bundle(kind, ident, expected)
        return expected
    except OSError:
        raise EvidenceError("Evidence storage is temporarily unavailable.") from None
    finally:
        if staging.exists() and staging.resolve() == staging and staging.parent == root / ".staging":
            shutil.rmtree(staging)


def acquisition_files(user, ident):
    output = prepared_output(user, ident)
    files = {}
    for variant, name, checksum in (
        ("original", "original.bin", output.source.source_sha256),
        ("normalized", "normalized.png", output.source.normalized_sha256),
        ("crop", "crop.png", output.cropped_sha256),
    ):
        try:
            path = image_file(user, ident, variant)
            data = _read(path, _limit(name))
        except OSError:
            raise EvidenceError("Acquisition storage is unavailable.") from None
        if digest(data) != checksum:
            raise EvidenceError("Acquisition evidence failed integrity verification.")
        files[name] = data
    # Round-trip dataclasses and tuples to the same JSON form stored in the database.
    files["acquisition.json"] = json_bytes(output.as_dict())
    return output, files
