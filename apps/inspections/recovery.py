"""Recover interrupted staging with all web writers stopped."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from apps.projects.services import audit, writer_lock
from common.private_evidence.storage import EvidenceError, read_bundle

from .models import PreparedDevice
from .workspaces import WorkspaceConflict, _finish_promotion


def recover_staging(*, apply=False):
    messages = []
    for item in PreparedDevice.objects.filter(state=PreparedDevice.State.PROMOTING).select_related("workspace"):
        try:
            read_bundle("inspection-staged", item.id, item.manifest)
            complete = True
        except EvidenceError:
            complete = False
        messages.append(f"Prepared device {item.id}: {'complete bundle' if complete else 'incomplete bundle'}")
        if not apply:
            continue
        if complete:
            try:
                _finish_promotion(item.workspace.owner, item.id)
                continue
            except (EvidenceError, PermissionDenied, ValidationError, WorkspaceConflict):
                pass
        with transaction.atomic():
            writer_lock()
            if PreparedDevice.objects.filter(pk=item.id, state=PreparedDevice.State.PROMOTING).update(
                    state=PreparedDevice.State.ABANDONED):
                audit(item.workspace.owner, "panel.promotion_abandoned", item.id)
    return messages
