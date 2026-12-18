"""Atomic panel submission and owner-scoped, verified Phase 6 input."""

from dataclasses import dataclass, field

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from apps.projects.services import active_devices, audit, writer_lock
from apps.references.publication import verified_reference
from common.private_evidence.storage import EvidenceError, digest, json_bytes, read_bundle
from inspection_engine.schemas import PerceptionResult, ProcessingStatus

from .models import (
    DeviceInspection,
    DeviceInspectionAttempt,
    PanelInspection,
    PanelWorkspace,
    PreparedDevice,
)
from .workspaces import (
    WorkspaceConflict,
    _binding_current,
    owned_workspace,
    readiness,
    require_operator,
)

COMPARISON_INPUT_VERSION = "panelsight.comparison_input.v1"


def inspection_live_config():
    from django.conf import settings

    from inspection_engine import config_from_django_settings
    from inspection_engine.exceptions import EngineError

    if not settings.INSPECTION_LIVE_ENABLED:
        raise ValidationError("Live panel inference is disabled by the deployment.")
    try:
        config = config_from_django_settings(settings)
        if config.provider != "abby":
            raise ValueError
        config.abby.require_api_key()
    except (EngineError, ValueError):
        raise ValidationError("Approved ABBY configuration and credentials are required.") from None
    return config


def submit_panel(user, workspace_id, *, revision):
    from apps.inspections.local_worker import wake_local_worker

    user = require_operator(user)
    workspace = owned_workspace(user, workspace_id)
    existing = PanelInspection.objects.filter(workspace=workspace).first()
    if existing:
        return existing
    inspection_live_config()
    state = readiness(user, workspace_id, verify_evidence=True)
    if not state["ready"]:
        raise ValidationError(state["issues"])
    if type(revision) is not int or workspace.revision != revision:
        raise WorkspaceConflict("This workspace changed. Reload before submitting.")
    with transaction.atomic():
        writer_lock()
        workspace = owned_workspace(user, workspace_id)
        existing = PanelInspection.objects.filter(workspace=workspace).first()
        if existing:
            return existing
        if workspace.state != PanelWorkspace.State.OPEN or workspace.revision != revision:
            raise WorkspaceConflict("This workspace changed. Reload before submitting.")
        if PanelInspection.objects.filter(project=workspace.project, panel_key=workspace.panel_key).exists():
            raise WorkspaceConflict("This Panel ID has already been submitted for the project.")
        devices = list(active_devices(workspace.project_id))
        expected_devices = {(str(d.id), d.name, d.mandatory) for d, _, _ in state["eligible"]}
        actual_devices = {(str(d.id), d.name, d.mandatory) for d in devices}
        # Include devices without references in the snapshot check. Mandatory ones already block readiness.
        if not expected_devices.issubset(actual_devices):
            raise WorkspaceConflict("Device configuration changed. Reload before submitting.")
        previous_devices = {(str(d.id), d.name, d.mandatory) for d in state["mandatory"]}
        if previous_devices != {(str(d.id), d.name, d.mandatory) for d in devices if d.mandatory}:
            raise WorkspaceConflict("Mandatory devices changed. Reload before submitting.")
        eligible = {d.id: (d, r, sha) for d, r, sha in state["eligible"]}
        staged = list(PreparedDevice.objects.filter(workspace=workspace, state=PreparedDevice.State.READY)
                      .select_related("device", "reference"))
        if {i.id for i in staged} != {i.id for i in state["staged"]}:
            raise WorkspaceConflict("Prepared devices changed. Reload before submitting.")
        for item in staged:
            binding = eligible.get(item.device_id)
            if (not binding or (item.reference_id, item.reference_version, item.reference_sha256, item.mandatory,
                                item.device_name) != (binding[1].id, binding[1].version, binding[2],
                                                      binding[0].mandatory, binding[0].name)
                    or not _binding_current(*binding)):
                raise WorkspaceConflict("A reference binding changed. Revalidate the device before submitting.")
        if not workspace.project.active:
            raise WorkspaceConflict("The project is archived.")
        expectations = [{"device_id": str(d.id), "device_name": d.name, "mandatory": d.mandatory,
                         "reference_id": str(eligible[d.id][1].id), "reference_version": eligible[d.id][1].version,
                         "reference_sha256": eligible[d.id][2]} for d in devices if d.mandatory]
        panel = PanelInspection.objects.create(workspace=workspace, project=workspace.project, inspector=user,
                                               panel_id=workspace.panel_id, panel_key=workspace.panel_key,
                                               expectations=expectations)
        for item in staged:
            device = DeviceInspection.objects.create(panel=panel, prepared=item, device=item.device,
                                                      device_name=item.device_name, reference=item.reference,
                                                      reference_version=item.reference_version,
                                                      reference_sha256=item.reference_sha256, mandatory=item.mandatory,
                                                      acquisition_id=item.acquisition_id, acquisition=item.acquisition,
                                                      evidence_manifest=item.manifest)
            attempt = DeviceInspectionAttempt.objects.create(inspection=device, requested_by=user, sequence=1)
            device.current_attempt = attempt
            device.save(update_fields=["current_attempt"])
            item.state = PreparedDevice.State.ATTACHED
            item.save(update_fields=["state"])
        workspace.state = PanelWorkspace.State.SUBMITTED
        workspace.revision += 1
        workspace.save(update_fields=["state", "revision", "updated_at"])
        audit(user, "panel.submitted", panel.id, workspace_id=str(workspace.id), devices=len(staged))
        transaction.on_commit(wake_local_worker)
        return panel


def owned_panel(user, panel_id):
    from .workspaces import identifier

    user = require_operator(user)
    try:
        return PanelInspection.objects.select_related("project", "inspector").get(
            pk=identifier(panel_id), inspector=user)
    except PanelInspection.DoesNotExist:
        raise PermissionDenied from None


@dataclass(frozen=True)
class ComparisonInput:
    metadata: dict
    reference_contract: dict
    perception: PerceptionResult
    reference_crop: bytes = field(repr=False)
    inspection_crop: bytes = field(repr=False)


def perception_matches(result, device, attempt):
    """Bind a provider result to the exact submitted device and acquisition."""
    acquisition = device.acquisition
    source = acquisition.get("source", {})
    return bool(result is not None and attempt.inspection_id == device.id
                and result.request_id == str(attempt.id) and result.acquisition_id == str(device.acquisition_id)
                and result.source_sha256 == source.get("source_sha256")
                and result.normalized_sha256 == source.get("normalized_sha256")
                and result.cropped_image_id == acquisition.get("cropped_image_id")
                and result.cropped_sha256 == acquisition.get("cropped_sha256")
                and result.provenance.provider == "abby" and result.provenance.endpoint_host == "api.abby.abb.com")


def load_comparison_input(user, panel_id, device_inspection_id):
    """Return verified pinned inputs for a future comparison. No comparison is performed."""
    from .workspaces import identifier

    panel = owned_panel(user, panel_id)
    try:
        device = DeviceInspection.objects.select_related("reference", "current_attempt").get(
            pk=identifier(device_inspection_id), panel=panel)
    except DeviceInspection.DoesNotExist:
        raise PermissionDenied from None
    attempt = device.current_attempt
    if not attempt or attempt.state not in {DeviceInspectionAttempt.State.COMPLETE,
                                            DeviceInspectionAttempt.State.PARTIAL,
                                            DeviceInspectionAttempt.State.REVIEW}:
        raise ValidationError("A completed perception is required.")
    contract, ref_files = verified_reference(device.reference)
    if (device.reference.version != device.reference_version
            or digest(json_bytes(contract)) != device.reference_sha256
            or device.reference.device_id != device.device_id or device.reference.project_id != panel.project_id):
        raise EvidenceError("Pinned reference verification failed.")
    staged = read_bundle("inspection-staged", device.prepared_id, device.evidence_manifest)
    if staged["acquisition.json"] != json_bytes(device.acquisition):
        raise EvidenceError("Inspection acquisition metadata failed verification.")
    files = read_bundle("inspection-attempts", attempt.id, attempt.manifest)
    perception = PerceptionResult.model_validate_json(files["perception.json"])
    if (not perception_matches(perception, device, attempt)
            or perception.cropped_sha256 != digest(staged["crop.png"])
            or perception.status == ProcessingStatus.ERROR):
        raise EvidenceError("Inspection perception verification failed.")
    metadata = {
        "schema_version": COMPARISON_INPUT_VERSION, "panel_inspection_id": str(panel.id),
        "device_inspection_id": str(device.id), "configured_device_id": str(device.device_id),
        "device_name": device.device_name, "reference_id": str(device.reference_id),
        "reference_version": device.reference_version, "reference_sha256": device.reference_sha256,
        "reference_evidence": device.reference.manifest, "inspection_evidence": device.evidence_manifest,
        "attempt_evidence": attempt.manifest, "attempt_id": str(attempt.id), "attempt_sequence": attempt.sequence,
        "processing_state": device.state, "perception_status": perception.status.value,
        "coordinates": perception.coordinates.model_dump(mode="json"),
        "attempt_provenance": attempt.provenance,
    }
    return ComparisonInput(metadata, contract, perception, ref_files["crop.png"], staged["crop.png"])
