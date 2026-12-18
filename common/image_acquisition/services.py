"""Shared acquisition lifecycle. All storage access is scoped to an owner and purpose."""
import logging
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from PIL import Image

from apps.acquisitions.models import Acquisition
from common.security.permissions import permitted

from .contracts import (
    SCHEMA_VERSION,
    AcquisitionOutput,
    Dimensions,
    ImageLimits,
    Orientation,
    SourceMetadata,
    output_from_dict,
)
from .coordinates import validate_crop
from .cropping import crop_image
from .decoding import decode_image
from .exceptions import AcquisitionConflict, AcquisitionError, AcquisitionMissing, ImageLimitError
from .quality import assess_quality
from .storage import PrivateStorage

logger = logging.getLogger("panelsight.acquisitions")


def configured_limits():
    return ImageLimits(
        settings.IMAGE_MAX_BYTES, settings.IMAGE_MAX_PIXELS, settings.IMAGE_MAX_SIDE,
        settings.IMAGE_MIN_SIDE, settings.IMAGE_MIN_CROP_SIDE, settings.IMAGE_BLUR_THRESHOLD,
        settings.IMAGE_DARK_FRACTION, settings.IMAGE_BRIGHT_FRACTION,
    )


def storage():
    return PrivateStorage(settings.MEDIA_ROOT)


def _lock():
    # SQLite serializes writers. Acquire the writer lock before checking lifecycle state.
    Acquisition.objects.filter(id=uuid.UUID(int=0)).update(status=F("status"))


def _authorized(user, purpose):
    return purpose in Acquisition.Purpose.values and permitted(user, purpose)


def owned_acquisition(user, ident):
    if not user.is_authenticated or not user.is_active:
        raise AcquisitionMissing("Acquisition not found.")
    item = Acquisition.objects.filter(
        id=ident, owner=user, expires_at__gt=timezone.now(),
        status__in=[Acquisition.Status.UPLOADED, Acquisition.Status.PREPARED],
    ).first()
    if not item or not _authorized(user, item.purpose):
        raise AcquisitionMissing("Acquisition not found.")
    return item


def read_upload(upload):
    data = bytearray()
    for chunk in upload.chunks():
        if len(data) + len(chunk) > settings.IMAGE_MAX_BYTES:
            raise ImageLimitError("Image exceeds the configured byte limit.")
        data.extend(chunk)
    return bytes(data)


def create_acquisition(user, purpose, method, data):
    if not _authorized(user, purpose):
        raise AcquisitionMissing("Acquisition not found.")
    if method not in {"upload", "camera"}:
        raise AcquisitionError("Acquisition method must be upload or camera.")
    decoded = decode_image(data, configured_limits())
    item = None
    files = storage()
    try:
        item = Acquisition.objects.create(
            owner=user, purpose=purpose, method=method, status=Acquisition.Status.STAGING,
            expires_at=timezone.now() + timedelta(seconds=settings.IMAGE_TTL_SECONDS),
        )
        with transaction.atomic():
            _lock()
            files.write(item.id, "original", lambda stream: stream.write(data))
            normalized_hash = files.write(
                item.id, "normalized",
                lambda stream: decoded.rgb.save(stream, "PNG", compress_level=3),
            )
            source = SourceMetadata(
                str(uuid.uuid5(item.id, "original")), decoded.source_sha256,
                str(uuid.uuid5(item.id, "normalized")), normalized_hash,
                decoded.original_dimensions, decoded.normalized_dimensions, decoded.orientation,
                decoded.source_format,
            )
            item.source = source.as_dict()
            item.status = Acquisition.Status.UPLOADED
            item.save(update_fields=["source", "status"])
        logger.info("Acquisition %s uploaded", item.id)
        return item
    except Exception:
        if item:
            try:
                files.remove_directory(item.id)
                item.delete()
            except OSError:
                logger.error("Could not clean up acquisition %s", item.id)
        raise
    finally:
        decoded.rgb.close()


def _source(data):
    orientation = data["orientation"]
    return SourceMetadata(
        data["source_image_id"], data["source_sha256"], data["normalized_image_id"],
        data["normalized_sha256"], Dimensions(**data["original_dimensions"]),
        Dimensions(**data["normalized_dimensions"]),
        Orientation(orientation["exif"], tuple(tuple(row) for row in
                                               orientation["original_to_normalized"])),
        data["source_format"],
    )


def prepare_acquisition(user, ident, crop_data):
    limits = configured_limits()
    files = storage()
    with transaction.atomic():
        _lock()
        item = owned_acquisition(user, ident)
        source = _source(item.source)
        crop = validate_crop(crop_data, source.normalized_dimensions, limits.min_crop_side)
        if item.status == Acquisition.Status.PREPARED:
            if item.output["crop"] == crop_data:
                return item.output
            raise AcquisitionConflict("This acquisition is already prepared. Upload a new image.")
        files.checked_path(item.id, "original", source.source_sha256)
        normalized = files.checked_path(item.id, "normalized", source.normalized_sha256)
        crop_id = uuid.uuid4()
        with Image.open(normalized) as image, crop_image(image, crop) as roi:
            quality, warnings = assess_quality(roi, limits)
            checksum = files.write(item.id, "crop",
                                   lambda stream: roi.save(stream, "PNG", compress_level=3), crop_id)
        output = AcquisitionOutput(
            str(item.id), SCHEMA_VERSION, item.method, source, crop,
            Dimensions(crop.width, crop.height), str(crop_id), checksum, quality, warnings,
            Acquisition.Status.PREPARED, item.created_at.isoformat(),
        ).as_dict()
        item.output = output
        item.status = Acquisition.Status.PREPARED
        item.save(update_fields=["output", "status"])
    logger.info("Acquisition %s prepared", item.id)
    return output


def image_file(user, ident, variant):
    item = owned_acquisition(user, ident)
    if variant == "original":
        return storage().checked_path(item.id, variant, item.source["source_sha256"])
    if variant == "normalized":
        return storage().checked_path(item.id, variant, item.source["normalized_sha256"])
    if variant == "crop" and item.status == Acquisition.Status.PREPARED:
        return storage().checked_path(item.id, variant, item.output["cropped_sha256"],
                                      item.output["cropped_image_id"])
    raise AcquisitionMissing("Image not found.")


def prepared_output(user, ident) -> AcquisitionOutput:
    """Read the prepared contract after authorization and crop integrity verification."""
    item = owned_acquisition(user, ident)
    if item.status != Acquisition.Status.PREPARED:
        raise AcquisitionConflict("The acquisition has not been prepared.")
    storage().checked_path(item.id, "crop", item.output["cropped_sha256"],
                           item.output["cropped_image_id"])
    return output_from_dict(item.output)


def cleanup_expired():
    """Remove only expired acquisition directories. Failed removals remain retryable."""
    count = 0
    for ident in Acquisition.objects.filter(expires_at__lte=timezone.now()).values_list(
        "id", flat=True
    ).iterator():
        with transaction.atomic():
            _lock()
            item = Acquisition.objects.filter(id=ident, expires_at__lte=timezone.now()).first()
            if not item:
                continue
            storage().remove_directory(item.id)
            item.delete()
            count += 1
    return count
