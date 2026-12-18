"""Compatibility boundary for the shared private evidence store."""

from common.private_evidence.storage import (
    EvidenceError,
    acquisition_files,
    bundle_path,
    digest,
    json_bytes,
    manifest,
    read_bundle,
    read_file,
    root_path,
    write_bundle,
)

__all__ = [
    "EvidenceError", "acquisition_files", "bundle_path", "digest", "json_bytes",
    "manifest", "read_bundle", "read_file", "root_path", "write_bundle",
]
