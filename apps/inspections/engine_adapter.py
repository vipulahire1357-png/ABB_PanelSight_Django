"""Authorized Phase 2 to Phase 3 boundary. No database work occurs during inference."""

import asyncio
import hashlib
import uuid
from dataclasses import dataclass, field

from asgiref.sync import sync_to_async
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection

from apps.acquisitions.models import Acquisition
from common.image_acquisition.exceptions import AcquisitionMissing, IntegrityFailure
from common.image_acquisition.services import image_file, owned_acquisition, prepared_output
from inspection_engine import (
    InferenceOptions,
    InputValidationError,
    InspectionEngine,
    PerceptionResult,
    config_from_django_settings,
    engine_input_from_acquisition,
    validate_engine_input,
)

PURPOSES = {
    "golden_reference": Acquisition.Purpose.SETUP,
    "inspection": Acquisition.Purpose.INSPECTION,
}


@dataclass(frozen=True)
class InspectionArtifacts:
    result: PerceptionResult
    annotated_png: bytes = field(repr=False)


def build_engine_input(user, acquisition_id, *, purpose, options=None, request_id=None):
    """Resolve authorization and read the exact crop bytes from private storage."""
    if not user or not user.is_authenticated or not user.is_active or user.pk is None:
        raise AcquisitionMissing("Acquisition not found.")
    try:
        acquisition_id = uuid.UUID(str(acquisition_id))
    except (ValueError, TypeError, AttributeError):
        raise AcquisitionMissing("Acquisition not found.") from None
    user = get_user_model()._default_manager.filter(pk=user.pk, is_active=True).first()
    if user is None:
        raise AcquisitionMissing("Acquisition not found.")
    item = owned_acquisition(user, acquisition_id)
    if purpose not in PURPOSES or item.purpose != PURPOSES[purpose]:
        raise AcquisitionMissing("Acquisition not found.")
    if options is not None and options.purpose != purpose:
        raise ValueError("Inference options must match the authorized purpose.")
    try:
        output = prepared_output(user, acquisition_id)
    except ValueError:
        raise InputValidationError("Unsupported acquisition schema.",
                                   code="acquisition_schema_unsupported") from None
    try:
        path = image_file(user, acquisition_id, "crop")
        with path.open("rb") as stream:
            png = stream.read(settings.IMAGE_MAX_BYTES + 1)
    except OSError:
        raise IntegrityFailure("Stored crop is unavailable.") from None
    if len(png) > settings.IMAGE_MAX_BYTES:
        raise IntegrityFailure("Stored crop exceeds the configured byte limit.")
    if hashlib.sha256(png).hexdigest() != output.cropped_sha256:
        raise IntegrityFailure("Stored crop integrity check failed.")
    return verified_engine_input(output, png, user=user, purpose=purpose, options=options,
                                 request_id=request_id)


def verified_engine_input(output, png, *, user, purpose, options=None, request_id=None, authorization_scope=None):
    item_input = engine_input_from_acquisition(
        output, png, authorization_scope=authorization_scope or f"user:{user.pk}:{purpose}",
        request_id=request_id, options=options or InferenceOptions(purpose=purpose),
    )
    config = config_from_django_settings(settings)
    validate_engine_input(item_input, config.limits)
    return item_input


def inspect_acquisition(user, acquisition_id, *, purpose, engine=None, options=None, request_id=None):
    """Run outside database transactions and return the result with a separate PNG derivative."""
    if connection.in_atomic_block:
        raise RuntimeError("Inspection must run outside a database transaction.")
    item = build_engine_input(
        user, acquisition_id, purpose=purpose, options=options, request_id=request_id,
    )
    engine = engine or InspectionEngine(config_from_django_settings(settings))
    result = engine.inspect_sync(item)
    return InspectionArtifacts(result=result, annotated_png=engine.annotate(item, result))


def _build_outside_transaction(user, acquisition_id, promoted_draft_id=None, panel_attempt_id=None, **kwargs):
    if connection.in_atomic_block:
        raise RuntimeError("Inspection must run outside a database transaction.")
    if panel_attempt_id is not None:
        if promoted_draft_id is not None:
            raise ValueError("Only one promoted evidence source is allowed.")
        from apps.inspections.jobs import promoted_panel_input

        return promoted_panel_input(user, acquisition_id, panel_attempt_id, **kwargs)
    if promoted_draft_id is not None:
        if kwargs["purpose"] != "golden_reference":
            raise AcquisitionMissing("Acquisition not found.")
        from apps.references.generation import promoted_engine_input

        return promoted_engine_input(user, acquisition_id, promoted_draft_id, **kwargs)
    return build_engine_input(user, acquisition_id, **kwargs)


async def inspect_acquisition_async(user, acquisition_id, *, purpose, engine, options=None,
                                    request_id=None, promoted_draft_id=None, panel_attempt_id=None):
    """Use a started, shared engine in an asynchronous worker."""
    item = await sync_to_async(_build_outside_transaction, thread_sensitive=True)(
        user, acquisition_id, purpose=purpose, options=options, request_id=request_id,
        promoted_draft_id=promoted_draft_id, panel_attempt_id=panel_attempt_id,
    )
    result = await engine.inspect(item)
    annotation = await asyncio.to_thread(engine.annotate, item, result)
    return InspectionArtifacts(result=result, annotated_png=annotation)
