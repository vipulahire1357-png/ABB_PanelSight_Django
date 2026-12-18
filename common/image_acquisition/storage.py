"""Private, write-once files addressed exclusively by server-generated UUIDs."""
import hashlib
import os
import shutil
import uuid
from pathlib import Path

from .exceptions import IntegrityFailure


def digest_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class PrivateStorage:
    def __init__(self, root):
        self.root = Path(root).resolve()

    def directory(self, acquisition_id):
        ident = str(uuid.UUID(str(acquisition_id)))
        base = self.root / "acquisitions"
        target = base / ident
        if base.resolve() != base or target.resolve() != target:
            raise IntegrityFailure("Invalid storage location.")
        return target

    def path(self, acquisition_id, variant, image_id=None):
        directory = self.directory(acquisition_id)
        if variant == "original":
            name = "original.bin"
        elif variant == "normalized":
            name = "normalized.png"
        elif variant == "crop" and image_id:
            name = f"crop-{uuid.UUID(str(image_id))}.png"
        else:
            raise IntegrityFailure("Invalid image variant.")
        target = directory / name
        if target.resolve() != target:
            raise IntegrityFailure("Invalid storage location.")
        return target

    def write(self, acquisition_id, variant, writer, image_id=None):
        target = self.path(acquisition_id, variant, image_id)
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temp = target.with_name(f".{uuid.uuid4()}.tmp")
        try:
            with temp.open("xb") as stream:
                writer(stream)
                stream.flush()
                os.fsync(stream.fileno())
            checksum = digest_file(temp)
            if os.name == "nt":
                os.rename(temp, target)
            else:
                os.link(temp, target)
            return checksum
        finally:
            temp.unlink(missing_ok=True)

    def checked_path(self, acquisition_id, variant, checksum, image_id=None):
        target = self.path(acquisition_id, variant, image_id)
        try:
            valid = target.is_file() and digest_file(target) == checksum
        except OSError:
            valid = False
        if not valid:
            raise IntegrityFailure("Stored image integrity check failed.")
        return target

    def remove_directory(self, acquisition_id):
        target = self.directory(acquisition_id)
        if target.parent != self.root / "acquisitions" or target == self.root:
            raise IntegrityFailure("Invalid cleanup location.")
        if target.exists():
            shutil.rmtree(target)
