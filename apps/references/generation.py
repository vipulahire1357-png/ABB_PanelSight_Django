"""Durable generation requests and review revisions. Provider calls run outside transactions."""

import json
import re
import uuid

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.acquisitions.models import Acquisition
from apps.inspections.engine_adapter import verified_engine_input
from apps.projects.models import ConfiguredDevice, Project
from apps.projects.services import audit, clean_description, require_admin, writer_lock
from common.image_acquisition.exceptions import AcquisitionMissing
from common.image_acquisition.services import owned_acquisition
from inspection_engine import config_from_django_settings
from inspection_engine.exceptions import EngineError
from inspection_engine.schemas import PerceptionResult, ProcessingStatus

from .evidence import (
    EvidenceError,
    acquisition_files,
    json_bytes,
    manifest,
    read_bundle,
    write_bundle,
)
from .models import GoldenReferenceDraft as Draft
from .models import (
    ReferenceCorrection,
    ReferenceReviewRevision,
)
from .models import ReferenceGenerationAttempt as Attempt
from .review import initial_review, parse_review, review_changes


class Conflict(ValueError):
    pass


def live_config():
    if not settings.REFERENCE_LIVE_ENABLED:
        raise ValidationError(
            "Live generation is disabled. For local development, paste the approved key into "
            "PANELSIGHT_ABBY_API_KEY in .env and restart runserver. If explicitly disabled, set "
            "PANELSIGHT_REFERENCE_LIVE_ENABLED=auto."
        )
    try:
        config = config_from_django_settings(settings)
        if config.provider != "abby":
            raise ValueError
        config.abby.require_api_key()
    except (EngineError, ValueError):
        raise ValidationError(
            "Approved ABBY configuration and credentials are required. Configure PANELSIGHT_ABBY_API_KEY "
            "securely on the server and check the gateway settings, then restart the server."
        ) from None
    return config


def owned_draft(user, ident):
    user = require_admin(user)
    try:
        return Draft.objects.select_related("project", "device", "current_attempt").get(pk=ident, owner=user)
    except Draft.DoesNotExist:
        raise PermissionDenied from None


def _eligible(project_id, device_id, *, lock=True):
    projects, devices = Project.objects.all(), ConfiguredDevice.objects.all()
    if lock:
        projects, devices = projects.select_for_update(), devices.select_for_update()
    project = projects.get(pk=project_id)
    device = devices.get(pk=device_id, project=project)
    if not project.active or not device.active:
        raise ValidationError("The project and device must be active.")
    return project, device


def create_draft(user, *, project_id, device_id, acquisition_id, description, creation_key):
    user = require_admin(user)
    description = clean_description(description)
    try:
        key = uuid.UUID(str(creation_key))
    except (ValueError, TypeError, AttributeError):
        raise ValidationError("Invalid generation identity.") from None

    def existing():
        draft = Draft.objects.filter(owner=user, creation_key=key).first()
        if draft and (str(draft.project_id), str(draft.device_id), str(draft.acquisition_id), draft.description) != (
                str(project_id), str(device_id), str(acquisition_id), description):
            raise Conflict("This generation identity belongs to a different request.")
        return draft

    found = existing()
    if found:
        return found, False
    item = owned_acquisition(user, acquisition_id)
    if item.purpose != Acquisition.Purpose.SETUP:
        raise AcquisitionMissing("Acquisition not found.")
    output, files = acquisition_files(user, acquisition_id)
    with transaction.atomic():
        writer_lock()
        found = existing()
        if found:
            return found, False
        project, device = _eligible(project_id, device_id)
        draft = Draft.objects.create(owner=user, project=project, device=device, acquisition_id=acquisition_id,
                                     acquisition=json.loads(json_bytes(output.as_dict())),
                                     base_manifest=manifest(files), description=description, creation_key=key)
        audit(user, "draft.promoting", draft.id)
    try:
        write_bundle("drafts", draft.id, files)
        with transaction.atomic():
            writer_lock()
            Draft.objects.filter(pk=draft.id, state=Draft.State.PROMOTING).update(state=Draft.State.PREPARED)
            audit(user, "draft.prepared", draft.id)
    except (EvidenceError, OSError):
        # The reconciliation command can recover a published bundle after a crash.
        audit(user, "draft.promotion_incomplete", draft.id)
        raise EvidenceError("Evidence promotion is incomplete. Ask the operator to reconcile it.") from None
    draft.refresh_from_db()
    return draft, True


def queue_generation(user, draft_id, revision, *, acknowledge_unknown=False, reconciliation_note=""):
    from apps.inspections.local_worker import wake_local_worker

    user = require_admin(user)
    live_config()
    with transaction.atomic():
        writer_lock()
        draft = owned_draft(user, draft_id)
        _eligible(draft.project_id, draft.device_id)
        if draft.revision != revision:
            raise Conflict("This draft changed. Reload before requesting generation.")
        if draft.state not in {Draft.State.PREPARED, Draft.State.ERROR, Draft.State.UNKNOWN,
                               Draft.State.REVIEW, Draft.State.READY}:
            raise Conflict("A generation is already pending or this draft cannot be changed.")
        was_unknown = draft.state == Draft.State.UNKNOWN
        if was_unknown and (not acknowledge_unknown or not isinstance(reconciliation_note, str)
                            or not 3 <= len(reconciliation_note.strip()) <= 500):
            raise Conflict("Record the gateway reconciliation before authorizing another request.")
        previous = draft.attempts.order_by("-sequence").first() if was_unknown else None
        attempt = Attempt.objects.create(draft=draft, requested_by=user, sequence=draft.attempts.count() + 1)
        draft.state = Draft.State.QUEUED
        draft.revision += 1
        draft.save(update_fields=["state", "revision", "updated_at"])
        audit(user, "generation.queued", draft.id, attempt_id=str(attempt.id),
              reconciled_attempt_id=str(previous.id) if previous else None,
              reconciliation_note=reconciliation_note.strip() if was_unknown else "")
        transaction.on_commit(wake_local_worker)
        return attempt


def promoted_engine_input(user, acquisition_id, draft_id, *, purpose, options=None, request_id=None):
    user = require_admin(user)
    draft = owned_draft(user, draft_id)
    if (purpose != "golden_reference" or str(draft.acquisition_id) != str(acquisition_id)
            or draft.state != Draft.State.PROCESSING or not draft.attempts.filter(
                id=request_id, state=Attempt.State.PROCESSING, requested_by=user).exists()):
        raise AcquisitionMissing("Acquisition not found.")
    _eligible(draft.project_id, draft.device_id, lock=False)
    if options is not None and options.purpose != purpose:
        raise ValueError("Inference options must match the authorized purpose.")
    files = read_bundle("drafts", draft.id, draft.base_manifest)
    if files["acquisition.json"] != json_bytes(draft.acquisition):
        raise EvidenceError("Acquisition metadata failed integrity verification.")
    return verified_engine_input(draft.acquisition, files["crop.png"], user=user, purpose=purpose,
                                 options=options, request_id=str(request_id))


def recover_processing():
    """Call only while holding the exclusive worker lock."""
    with transaction.atomic():
        writer_lock()
        for attempt in Attempt.objects.filter(state=Attempt.State.PROCESSING):
            attempt.state, attempt.error_code, attempt.finished_at = Attempt.State.UNKNOWN, "worker_interrupted", timezone.now()
            attempt.save(update_fields=["state", "error_code", "finished_at"])
            Draft.objects.filter(pk=attempt.draft_id, state=Draft.State.PROCESSING).update(
                state=Draft.State.UNKNOWN, revision=F("revision") + 1)
            audit(attempt.requested_by, "generation.outcome_unknown", attempt.draft_id, attempt_id=str(attempt.id))


def claim_attempt():
    with transaction.atomic():
        writer_lock()
        attempt = Attempt.objects.filter(state=Attempt.State.QUEUED).order_by("created_at").first()
        if not attempt:
            return None
        draft = Draft.objects.get(pk=attempt.draft_id)
        if draft.state != Draft.State.QUEUED:
            raise Conflict("Generation state is inconsistent.")
        attempt.state, attempt.started_at = Attempt.State.PROCESSING, timezone.now()
        attempt.save(update_fields=["state", "started_at"])
        draft.state = Draft.State.PROCESSING
        draft.save(update_fields=["state", "updated_at"])
        return attempt.id


def finish_attempt(attempt_id, result=None, annotation=None, *, code="", unknown=False):
    files = None
    if result is not None and annotation is not None:
        files = {"perception.json": json_bytes(result.model_dump(mode="json")), "annotation.png": annotation}
        expected = manifest(files)
        Attempt.objects.filter(pk=attempt_id, state=Attempt.State.PROCESSING).update(manifest=expected)
        write_bundle("attempts", attempt_id, files)
    with transaction.atomic():
        writer_lock()
        attempt = Attempt.objects.get(pk=attempt_id)
        draft = Draft.objects.get(pk=attempt.draft_id)
        if attempt.state != Attempt.State.PROCESSING or draft.state != Draft.State.PROCESSING:
            raise Conflict("Generation ownership changed.")
        trusted = (result is not None and result.status != ProcessingStatus.ERROR
                   and result.provenance.provider == "abby" and result.provenance.endpoint_host == "api.abby.abb.com"
                   and result.request_id == str(attempt.id) and result.acquisition_id == str(draft.acquisition_id)
                   and result.cropped_sha256 == draft.acquisition["cropped_sha256"] and bool(files))
        if trusted:
            attempt.state = Attempt.State.SUCCEEDED
            draft.current_attempt = attempt
            draft.review = initial_review(result)
            draft.state = Draft.State.REVIEW
        else:
            attempt.state = Attempt.State.UNKNOWN if unknown else Attempt.State.ERROR
            attempt.error_code = code if re.fullmatch(r"[a-z0-9_]{1,80}", code) else "generation_failed"
            draft.state = Draft.State.UNKNOWN if unknown else Draft.State.ERROR
        attempt.finished_at = timezone.now()
        attempt.save(update_fields=["state", "error_code", "finished_at"])
        draft.revision += 1
        draft.save(update_fields=["current_attempt", "review", "state", "revision", "updated_at"])
        audit(attempt.requested_by, "generation." + attempt.state, draft.id, attempt_id=str(attempt.id))


def attempt_context(attempt_id):
    attempt = Attempt.objects.select_related("requested_by", "draft").get(pk=attempt_id)
    bypass = attempt.sequence > 1 or bool(attempt.draft.based_on_id)
    return attempt.requested_by, attempt.draft_id, attempt.draft.acquisition_id, bypass


def load_result(draft):
    if not draft.current_attempt_id or draft.current_attempt.state != Attempt.State.SUCCEEDED:
        raise Conflict("No successful generation is available.")
    files = read_bundle("attempts", draft.current_attempt_id, draft.current_attempt.manifest)
    result = PerceptionResult.model_validate_json(files["perception.json"])
    if (result.request_id != str(draft.current_attempt_id) or result.acquisition_id != str(draft.acquisition_id)
            or result.cropped_sha256 != draft.acquisition["cropped_sha256"]
            or result.provenance.provider != "abby" or result.provenance.endpoint_host != "api.abby.abb.com"):
        raise EvidenceError("The perception identity does not match the draft.")
    return result, files


def save_review(user, draft_id, revision, data, reason):
    user = require_admin(user)
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500:
        raise ValidationError("Enter a correction reason of 3 to 500 characters.")
    snapshot = owned_draft(user, draft_id)
    if snapshot.revision != revision or snapshot.state not in {Draft.State.REVIEW, Draft.State.READY}:
        raise Conflict("This draft changed. Reload before saving.")
    result, _ = load_result(snapshot)
    cleaned = parse_review(data, result)
    with transaction.atomic():
        writer_lock()
        draft = owned_draft(user, draft_id)
        if (draft.revision != revision or draft.current_attempt_id != snapshot.current_attempt_id
                or draft.state not in {Draft.State.REVIEW, Draft.State.READY}):
            raise Conflict("This draft changed. Reload before saving.")
        changes = review_changes(draft.review, cleaned)
        if not changes:
            return draft
        draft.revision += 1
        draft.review, draft.state = cleaned, Draft.State.REVIEW
        ReferenceCorrection.objects.bulk_create([
            ReferenceCorrection(draft=draft, attempt=draft.current_attempt, revision=draft.revision,
                                observation_id=ident, original=before, corrected=after,
                                reason=reason.strip(), actor=user) for ident, before, after in changes
        ])
        ReferenceReviewRevision.objects.create(draft=draft, attempt=draft.current_attempt,
                                               revision=draft.revision, content=cleaned, actor=user)
        draft.save(update_fields=["review", "state", "revision", "updated_at"])
        audit(user, "review.corrected", draft.id, revision=draft.revision, count=len(changes))
        return draft


def discard_draft(user, draft_id, revision):
    user = require_admin(user)
    with transaction.atomic():
        writer_lock()
        draft = owned_draft(user, draft_id)
        if draft.revision != revision or draft.state not in {
            Draft.State.PREPARED, Draft.State.REVIEW, Draft.State.READY, Draft.State.ERROR, Draft.State.UNKNOWN,
        }:
            raise Conflict("This draft cannot be discarded in its current state.")
        draft.state = Draft.State.DISCARDED
        draft.revision += 1
        draft.save(update_fields=["state", "revision", "updated_at"])
        audit(user, "draft.discarded", draft.id)
