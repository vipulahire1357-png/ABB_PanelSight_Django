"""Versioned, immutable reference publication and lifecycle."""

import json
import uuid

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.projects.services import audit, require_admin, writer_lock

from .evidence import EvidenceError, json_bytes, manifest, read_bundle, write_bundle
from .generation import Conflict, _eligible, load_result, owned_draft
from .models import GoldenReference as Reference
from .models import GoldenReferenceDraft as Draft
from .models import ReferenceCorrection, ReferenceReviewRevision
from .review import initial_review, parse_review, review_changes, reviewed_annotation

CONTRACT_VERSION = "panelsight.golden_reference.v1"


def approve_review(user, draft_id, revision, *, confirmed):
    user = require_admin(user)
    if confirmed is not True:
        raise ValidationError("Confirm the physical device and review before continuing.")
    snapshot = owned_draft(user, draft_id)
    result, _ = load_result(snapshot)
    review = parse_review(snapshot.review, result, final=True)
    with transaction.atomic():
        writer_lock()
        draft = owned_draft(user, draft_id)
        if (draft.revision != revision or draft.state != Draft.State.REVIEW
                or draft.current_attempt_id != snapshot.current_attempt_id):
            raise Conflict("This draft changed. Reload before approving.")
        draft.review = review
        draft.state = Draft.State.READY
        draft.revision += 1
        draft.save(update_fields=["review", "state", "revision", "updated_at"])
        audit(user, "review.confirmed", draft.id, revision=draft.revision)
        return draft


def _corrections(draft):
    return [{"observation_id": c.observation_id, "original": c.original, "corrected": c.corrected,
             "reason": c.reason, "actor_id": str(c.actor_id), "timestamp": c.created_at.isoformat(),
             "revision": c.revision, "attempt_id": str(c.attempt_id)}
            for c in draft.corrections.order_by("revision", "created_at", "id")]


def _publication_files(reference, draft):
    result, ai = load_result(draft)
    review = parse_review(draft.review, result, final=True)
    base = read_bundle("drafts", draft.id, draft.base_manifest)
    if base["acquisition.json"] != json_bytes(draft.acquisition):
        raise EvidenceError("Acquisition metadata does not match the evidence.")
    corrections = _corrections(draft)
    files = {**base, "perception.json": ai["perception.json"], "ai-annotation.png": ai["annotation.png"],
             "review.json": json_bytes(review), "corrections.json": json_bytes(corrections),
             "annotation.png": reviewed_annotation(base["crop.png"], result, review)}
    ferrules = []
    positions = {"upper": 0, "lower": 0}
    for observation in review["ferrules"]:
        row = observation["row"]
        positions[row] += 1
        ferrules.append({**observation, "position": positions[row]})
    contract = {
        "schema_version": CONTRACT_VERSION, "reference_id": str(reference.id),
        "project_id": str(reference.project_id), "configured_device_id": str(reference.device_id),
        "device_name": reference.device_name, "version": reference.version,
        "based_on_reference_id": str(draft.based_on_id) if draft.based_on_id else None,
        "administrator": {"id": str(reference.submitted_by_id), "username": reference.submitted_by.get_username()},
        "description": draft.description, "created_at": draft.created_at.isoformat(),
        "submitted_at": reference.submitted_at.isoformat(), "acquisition": draft.acquisition,
        "device_bbox": review["device_bbox"], "device_id": review["device_id"],
        "ferrules": ferrules, "row_expectations": review["rows"], "resolutions": review["resolutions"],
        "source_perception": {"attempt_id": str(draft.current_attempt_id), "request_id": result.request_id,
                              "schema_version": result.schema_version,
                              "sha256": draft.current_attempt.manifest["perception.json"]["sha256"]},
        "provenance": result.provenance.model_dump(mode="json"), "corrections": corrections,
        "evidence_manifest": manifest(files),
    }
    files["reference.json"] = json_bytes(contract)
    return files


def verified_reference(reference):
    files = read_bundle("references", reference.id, reference.manifest)
    try:
        contract = json.loads(files["reference.json"])
        expected = manifest({k: v for k, v in files.items() if k != "reference.json"})
        if (contract["schema_version"] != CONTRACT_VERSION or contract["reference_id"] != str(reference.id)
                or contract["project_id"] != str(reference.project_id)
                or contract["configured_device_id"] != str(reference.device_id)
                or contract["version"] != reference.version or contract["evidence_manifest"] != expected
                or contract["provenance"]["provider"] != "abby"
                or contract["provenance"]["endpoint_host"] != "api.abby.abb.com"):
            raise EvidenceError("Reference contract failed verification.")
    except (ValueError, KeyError, TypeError):
        raise EvidenceError("Reference contract failed verification.") from None
    return contract, files


def _finalize(reference_id):
    reference = Reference.objects.select_related("draft").get(pk=reference_id)
    verified_reference(reference)
    with transaction.atomic():
        writer_lock()
        reference = Reference.objects.select_for_update().get(pk=reference_id)
        if reference.state != Reference.State.PUBLISHING:
            raise Conflict("Publication state changed.")
        _eligible(reference.project_id, reference.device_id)
        draft = Draft.objects.get(pk=reference.draft_id)
        if draft.state != Draft.State.SUBMITTING or draft.current_attempt_id != reference.source_attempt_id:
            raise Conflict("Publication draft changed.")
        Reference.objects.filter(device_id=reference.device_id, state=Reference.State.ACTIVE).update(
            state=Reference.State.RETIRED)
        reference.state = Reference.State.ACTIVE
        reference.save(update_fields=["state"])
        draft.state = Draft.State.SUBMITTED
        draft.revision += 1
        draft.save(update_fields=["state", "revision", "updated_at"])
        audit(reference.submitted_by, "reference.submitted", reference.id, version=reference.version)
        return reference


def fail_publication(reference_id):
    with transaction.atomic():
        writer_lock()
        reference = Reference.objects.select_for_update().get(pk=reference_id)
        if reference.state != Reference.State.PUBLISHING:
            return
        reference.state = Reference.State.FAILED
        reference.save(update_fields=["state"])
        draft = Draft.objects.get(pk=reference.draft_id)
        draft.state = Draft.State.READY
        draft.revision += 1
        draft.save(update_fields=["state", "revision", "updated_at"])
        audit(reference.submitted_by, "reference.publication_failed", reference.id)


def submit_reference(user, draft_id, revision, *, confirmed):
    user = require_admin(user)
    if confirmed is not True:
        raise ValidationError("Confirm the correctly assembled physical device before submission.")
    snapshot = owned_draft(user, draft_id)
    result, _ = load_result(snapshot)
    parse_review(snapshot.review, result, final=True)
    with transaction.atomic():
        writer_lock()
        draft = owned_draft(user, draft_id)
        if (draft.revision != revision or draft.state != Draft.State.READY
                or draft.current_attempt_id != snapshot.current_attempt_id):
            raise Conflict("Approve the current draft before submitting.")
        project, device = _eligible(draft.project_id, draft.device_id)
        if Reference.objects.filter(device=device, state=Reference.State.PUBLISHING).exists():
            raise Conflict("A reference for this device is already being published.")
        device.reference_counter += 1
        device.save(update_fields=["reference_counter"])
        reference = Reference.objects.create(project=project, device=device, draft=draft,
                                             source_attempt=draft.current_attempt, version=device.reference_counter,
                                             device_name=device.name, device_id_text=draft.review["device_id"]["text"],
                                             upper_count=sum(f["row"] == "upper" for f in draft.review["ferrules"]),
                                             lower_count=sum(f["row"] == "lower" for f in draft.review["ferrules"]),
                                             submitted_by=user, submitted_at=timezone.now())
        draft.state = Draft.State.SUBMITTING
        draft.revision += 1
        draft.save(update_fields=["state", "revision", "updated_at"])
        audit(user, "reference.publishing", reference.id, version=reference.version)
    try:
        files = _publication_files(reference, draft)
        Reference.objects.filter(pk=reference.id, state=Reference.State.PUBLISHING).update(manifest=manifest(files))
        write_bundle("references", reference.id, files)
        return _finalize(reference.id)
    except (EvidenceError, OSError, ValidationError, Conflict):
        # Preserve all files and the failed version for investigation.
        fail_publication(reference.id)
        raise EvidenceError("Reference publication failed. Existing evidence was preserved.") from None


def set_reference_active(user, reference_id, *, active):
    user = require_admin(user)
    if not isinstance(active, bool):
        raise ValidationError("Choose a valid reference action.")
    reference = Reference.objects.get(pk=reference_id)
    if active:
        verified_reference(reference)
    with transaction.atomic():
        writer_lock()
        reference = Reference.objects.select_for_update().get(pk=reference_id)
        if reference.state not in {Reference.State.ACTIVE, Reference.State.RETIRED}:
            raise Conflict("Only submitted references can change status.")
        if active:
            _eligible(reference.project_id, reference.device_id)
            if Reference.objects.filter(device_id=reference.device_id, state=Reference.State.PUBLISHING).exists():
                raise Conflict("A reference is being published for this device.")
            Reference.objects.filter(device_id=reference.device_id, state=Reference.State.ACTIVE).exclude(
                pk=reference.id).update(state=Reference.State.RETIRED)
        reference.state = Reference.State.ACTIVE if active else Reference.State.RETIRED
        reference.save(update_fields=["state"])
        audit(user, "reference.activated" if active else "reference.retired", reference.id)
        return reference


def active_reference(project_id, device_id):
    """Phase 5 selection boundary. Callers still authorize their own inspection access."""
    reference = Reference.objects.get(project_id=project_id, device_id=device_id, state=Reference.State.ACTIVE,
                                      project__archived_at__isnull=True, device__active=True)
    contract, _ = verified_reference(reference)
    return reference, contract


def clone_reference(user, reference_id, creation_key):
    user = require_admin(user)
    try:
        creation_key = uuid.UUID(str(creation_key))
    except (ValueError, TypeError, AttributeError):
        raise ValidationError("Invalid draft identity.") from None
    reference = Reference.objects.select_related("source_attempt").get(
        pk=reference_id, state__in=[Reference.State.ACTIVE, Reference.State.RETIRED])
    contract, files = verified_reference(reference)
    base = {name: files[name] for name in ("original.bin", "normalized.png", "crop.png", "acquisition.json")}
    result, _ = load_result(reference.draft)
    review = parse_review(json.loads(files["review.json"]), result)
    with transaction.atomic():
        writer_lock()
        existing = Draft.objects.filter(owner=user, creation_key=creation_key).first()
        if existing:
            if existing.based_on_id != reference.id:
                raise Conflict("This identity belongs to a different draft.")
            return existing
        project, device = _eligible(reference.project_id, reference.device_id)
        draft = Draft.objects.create(owner=user, project=project, device=device, based_on=reference,
                                     acquisition_id=reference.draft.acquisition_id,
                                     acquisition=contract["acquisition"], base_manifest=manifest(base),
                                     description=reference.draft.description, current_attempt=reference.source_attempt,
                                     review=review, creation_key=creation_key)
        audit(user, "draft.version_created", draft.id, reference_id=str(reference.id))
    write_bundle("drafts", draft.id, base)
    with transaction.atomic():
        writer_lock()
        draft.state = Draft.State.REVIEW
        draft.save(update_fields=["state", "updated_at"])
        ReferenceReviewRevision.objects.create(draft=draft, attempt=reference.source_attempt,
                                               revision=draft.revision, content=review, actor=user)
        ReferenceCorrection.objects.bulk_create([
            ReferenceCorrection(draft=draft, attempt=reference.source_attempt, revision=draft.revision,
                                observation_id=ident, original=before, corrected=after,
                                reason=f"Copied reviewed reference version {reference.version}.", actor=user)
            for ident, before, after in review_changes(initial_review(result), review)
        ])
    return draft
