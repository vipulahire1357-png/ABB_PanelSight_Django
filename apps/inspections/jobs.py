"""Durable device perception claims, evidence, retry and recovery."""

import re

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from apps.inspections.models import DeviceInspection as Device
from apps.inspections.models import DeviceInspectionAttempt as Attempt
from apps.inspections.models import PanelInspection as Panel
from apps.inspections.submissions import inspection_live_config, owned_panel, perception_matches
from apps.inspections.workspaces import WorkspaceConflict, identifier, require_operator
from apps.projects.services import audit, writer_lock
from apps.references.publication import verified_reference
from common.private_evidence.storage import digest, json_bytes, read_bundle, write_bundle
from inspection_engine.schemas import ProcessingStatus


def refresh_panel(panel_id):
    states = list(Device.objects.filter(panel_id=panel_id).values_list("state", flat=True))
    if Device.State.PROCESSING in states:
        state = Panel.State.PROCESSING
    elif Device.State.QUEUED in states:
        state = Panel.State.QUEUED
    elif all(s == Device.State.COMPLETE for s in states):
        state = Panel.State.COMPLETE
    else:
        state = Panel.State.ATTENTION
    Panel.objects.filter(pk=panel_id).update(state=state)


def claim_device_attempt():
    with transaction.atomic():
        writer_lock()
        attempt = Attempt.objects.filter(state=Attempt.State.QUEUED).order_by("created_at", "id").first()
        if not attempt:
            return None
        device = Device.objects.get(pk=attempt.inspection_id)
        if device.state != Device.State.QUEUED or device.current_attempt_id != attempt.id:
            raise WorkspaceConflict("Device queue state is inconsistent.")
        attempt.state, attempt.started_at = Attempt.State.PROCESSING, timezone.now()
        attempt.save(update_fields=["state", "started_at"])
        device.state = Device.State.PROCESSING
        device.save(update_fields=["state"])
        refresh_panel(device.panel_id)
        return attempt.id


def attempt_context(attempt_id):
    attempt = Attempt.objects.select_related("requested_by", "inspection__panel").get(pk=attempt_id)
    return attempt.requested_by, attempt.inspection.acquisition_id, attempt.sequence


def promoted_panel_input(user, acquisition_id, attempt_id, *, purpose, options=None, request_id=None):
    from apps.inspections.engine_adapter import verified_engine_input

    user = require_operator(user)
    try:
        attempt = Attempt.objects.select_related("inspection__panel", "inspection__reference").get(
            pk=identifier(attempt_id), requested_by=user, state=Attempt.State.PROCESSING,
            inspection__panel__inspector=user, inspection__state=Device.State.PROCESSING)
    except Attempt.DoesNotExist:
        raise PermissionDenied from None
    device = attempt.inspection
    if (purpose != "inspection" or str(request_id) != str(attempt.id)
            or str(acquisition_id) != str(device.acquisition_id) or device.current_attempt_id != attempt.id
            or (options and options.purpose != purpose)):
        raise PermissionDenied
    contract, _ = verified_reference(device.reference)
    if (digest(json_bytes(contract)) != device.reference_sha256 or device.reference.version != device.reference_version
            or device.reference.device_id != device.device_id or device.reference.project_id != device.panel.project_id):
        raise ValueError("Pinned reference does not match.")
    files = read_bundle("inspection-staged", device.prepared_id, device.evidence_manifest)
    if files["acquisition.json"] != json_bytes(device.acquisition):
        raise ValueError("Acquisition metadata does not match.")
    return verified_engine_input(device.acquisition, files["crop.png"], user=user, purpose=purpose,
                                 options=options, request_id=str(attempt.id),
                                 authorization_scope=f"user:{user.pk}:inspection:device:{device.id}")


def finish_device_attempt(attempt_id, result=None, annotation=None, *, code="", unknown=False):
    files = None
    attempt = Attempt.objects.select_related("inspection").get(pk=attempt_id)
    device = attempt.inspection
    trusted = annotation is not None and perception_matches(result, device, attempt)
    if trusted:
        files = {"perception.json": json_bytes(result.model_dump(mode="json")), "annotation.png": annotation,
                 "metrics.json": json_bytes(result.metrics.model_dump(mode="json")),
                 "issues.json": json_bytes([i.model_dump(mode="json") for i in result.issues])}
        from common.private_evidence.storage import manifest

        expected = manifest(files)
        Attempt.objects.filter(pk=attempt_id, state=Attempt.State.PROCESSING).update(manifest=expected)
        write_bundle("inspection-attempts", attempt_id, files)
    with transaction.atomic():
        writer_lock()
        attempt = Attempt.objects.get(pk=attempt_id)
        device = Device.objects.get(pk=attempt.inspection_id)
        if attempt.state != Attempt.State.PROCESSING or device.current_attempt_id != attempt.id:
            raise WorkspaceConflict("Device attempt ownership changed.")
        if trusted and result.status != ProcessingStatus.ERROR:
            state = {ProcessingStatus.COMPLETE: Attempt.State.COMPLETE, ProcessingStatus.PARTIAL: Attempt.State.PARTIAL,
                     ProcessingStatus.REVIEW_REQUIRED: Attempt.State.REVIEW}[result.status]
        else:
            ambiguous = unknown or bool(trusted and result.error and result.error.ambiguous_outcome)
            state = Attempt.State.UNKNOWN if ambiguous else Attempt.State.ERROR
        error_code = (result.error.code if trusted and result.error else code) if state in {
            Attempt.State.ERROR, Attempt.State.UNKNOWN} else ""
        attempt.state, attempt.finished_at = state, timezone.now()
        attempt.error_code = error_code if re.fullmatch(r"[a-z0-9_]{1,80}", error_code or "") else ""
        if trusted:
            attempt.provenance = result.provenance.model_dump(mode="json")
        attempt.save(update_fields=["state", "finished_at", "error_code", "provenance"])
        device.state = state
        device.save(update_fields=["state"])
        refresh_panel(device.panel_id)
        audit(attempt.requested_by, "panel.perception_" + state, device.id, attempt_id=str(attempt.id))


def recover_device_processing():
    """Run while holding the shared worker lock."""
    with transaction.atomic():
        writer_lock()
        for attempt in Attempt.objects.filter(state=Attempt.State.PROCESSING):
            attempt.state, attempt.error_code, attempt.finished_at = Attempt.State.UNKNOWN, "worker_interrupted", timezone.now()
            attempt.save(update_fields=["state", "error_code", "finished_at"])
            device = Device.objects.get(pk=attempt.inspection_id)
            if device.current_attempt_id == attempt.id:
                device.state = Device.State.UNKNOWN
                device.save(update_fields=["state"])
                refresh_panel(device.panel_id)
            audit(attempt.requested_by, "panel.outcome_unknown", device.id, attempt_id=str(attempt.id))


def retry_device(user, panel_id, device_id, attempt_id, *, acknowledge_unknown=False, reconciliation_note=""):
    from apps.inspections.local_worker import wake_local_worker

    user = require_operator(user)
    panel = owned_panel(user, panel_id)
    inspection_live_config()
    with transaction.atomic():
        writer_lock()
        try:
            device = Device.objects.get(pk=identifier(device_id), panel=panel)
        except Device.DoesNotExist:
            raise PermissionDenied from None
        if (device.current_attempt_id != identifier(attempt_id)
                or device.state not in {Device.State.ERROR, Device.State.UNKNOWN}):
            raise WorkspaceConflict("This device has changed or cannot be retried.")
        if device.state == Device.State.UNKNOWN and (
                acknowledge_unknown is not True or not isinstance(reconciliation_note, str)
                or not 3 <= len(reconciliation_note.strip()) <= 500):
            raise WorkspaceConflict("Reconcile the gateway outcome and record a note before retrying.")
        previous = device.current_attempt_id
        sequence = device.attempts.order_by("-sequence").values_list("sequence", flat=True).first() + 1
        attempt = Attempt.objects.create(inspection=device, sequence=sequence, requested_by=user,
                                         reconciliation_note=reconciliation_note.strip()
                                         if device.state == Device.State.UNKNOWN else "")
        device.current_attempt, device.state = attempt, Device.State.QUEUED
        device.save(update_fields=["current_attempt", "state"])
        refresh_panel(panel.id)
        audit(user, "panel.perception_retried", device.id, attempt_id=str(attempt.id), previous=str(previous))
        transaction.on_commit(wake_local_worker)
        return attempt
