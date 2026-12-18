"""Recovery for interrupted filesystem publication. Run with web writers stopped."""

import uuid

from django.db import transaction

from apps.projects.services import audit, writer_lock

from .evidence import EvidenceError, read_bundle, root_path
from .generation import load_result
from .models import GoldenReference as Reference
from .models import GoldenReferenceDraft as Draft
from .models import ReferenceCorrection, ReferenceReviewRevision
from .publication import _finalize, fail_publication, verified_reference
from .review import initial_review, review_changes


def recover_promotions(*, apply=False):
    messages = []
    for draft in Draft.objects.filter(state=Draft.State.PROMOTING).select_related("owner", "current_attempt"):
        try:
            read_bundle("drafts", draft.id, draft.base_manifest)
            valid = True
        except EvidenceError:
            valid = False
        messages.append(f"Draft {draft.id}: {'complete bundle' if valid else 'incomplete bundle'}")
        if not apply:
            continue
        if valid:
            changes = []
            if draft.based_on_id and draft.current_attempt_id:
                result, _ = load_result(draft)
                changes = review_changes(initial_review(result), draft.review)
            with transaction.atomic():
                writer_lock()
                if not Draft.objects.filter(pk=draft.id, state=Draft.State.PROMOTING).exists():
                    continue
                if draft.based_on_id and draft.current_attempt_id:
                    ReferenceReviewRevision.objects.create(draft=draft, attempt=draft.current_attempt,
                                                           revision=draft.revision, content=draft.review,
                                                           actor=draft.owner)
                    ReferenceCorrection.objects.bulk_create([
                        ReferenceCorrection(draft=draft, attempt=draft.current_attempt, revision=draft.revision,
                                            observation_id=ident, original=before, corrected=after,
                                            reason="Recovered copied reference review.", actor=draft.owner)
                        for ident, before, after in changes
                    ])
                draft.state = Draft.State.REVIEW if draft.current_attempt_id else Draft.State.PREPARED
                draft.save(update_fields=["state", "updated_at"])
                audit(draft.owner, "draft.recovered", draft.id)
        else:
            with transaction.atomic():
                writer_lock()
                draft.state = Draft.State.DISCARDED
                draft.save(update_fields=["state", "updated_at"])
                audit(draft.owner, "draft.promotion_incomplete", draft.id)
    return messages


def recover_publications(*, apply=False):
    messages = []
    for reference in Reference.objects.filter(state=Reference.State.PUBLISHING):
        try:
            verified_reference(reference)
            valid = True
        except EvidenceError:
            valid = False
        messages.append(f"Reference {reference.id}: {'complete bundle' if valid else 'incomplete bundle'}")
        if apply:
            if valid:
                try:
                    _finalize(reference.id)
                except (ValueError, Reference.DoesNotExist):
                    fail_publication(reference.id)
            else:
                fail_publication(reference.id)
    return messages


def quarantine_staging(*, apply=False):
    root = root_path()
    staging = root / ".staging"
    if not staging.exists():
        return []
    if staging.resolve() != staging:
        raise EvidenceError("Invalid staging directory.")
    messages = []
    for path in staging.iterdir():
        try:
            ident = uuid.UUID(path.name)
        except ValueError:
            continue
        if path.resolve() != path or not path.is_dir() or str(ident) != path.name:
            continue
        messages.append(f"Staging bundle {ident}: quarantine")
        if apply:
            quarantine = root / ".quarantine"
            if quarantine.resolve() != quarantine:
                raise EvidenceError("Invalid quarantine directory.")
            quarantine.mkdir(exist_ok=True, mode=0o700)
            path.rename(quarantine / str(ident))
    return messages
