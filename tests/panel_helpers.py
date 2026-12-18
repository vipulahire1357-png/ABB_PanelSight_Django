"""Synthetic-only helpers for panel workflow tests."""

import uuid

from apps.inspections.workspaces import create_workspace, stage_device
from apps.references.generation import queue_generation, save_review
from apps.references.publication import approve_review, submit_reference
from common.image_acquisition.services import create_acquisition, prepare_acquisition
from tests.image_helpers import encode, pattern
from tests.test_reference_workflow import draft_for, reviewed, run_mock_gateway

RECT = {"x": 10, "y": 10, "width": 300, "height": 220}


def acquisition(user, purpose="inspection"):
    item = create_acquisition(user, purpose, "upload", encode(pattern(340, 250)))
    prepare_acquisition(user, item.id, RECT)
    return item


def publish_reference(admin, project, device):
    item = acquisition(admin, "setup")
    draft = draft_for((admin, project, device, item))
    queue_generation(admin, draft.id, draft.revision)
    run_mock_gateway(draft)
    draft = save_review(admin, draft.id, draft.revision, reviewed(draft), "Physical device checked")
    draft = approve_review(admin, draft.id, draft.revision, confirmed=True)
    return submit_reference(admin, draft.id, draft.revision, confirmed=True)


def workspace_for(user, project, panel_id="INLVS-P001"):
    return create_workspace(user, project.id, panel_id, uuid.uuid4())


def stage(user, workspace, device, *, replaces=None, item=None, key=None):
    item = item or acquisition(user)
    workspace.refresh_from_db()
    return stage_device(user, workspace.id, revision=workspace.revision, device_id=device.id,
                        acquisition_id=item.id, operation_key=key or uuid.uuid4(), replaces=replaces)
