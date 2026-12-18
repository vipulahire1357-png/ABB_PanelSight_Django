"""Owner-scoped panel preparation and verified reference binding."""

import json
import re
import uuid

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from apps.acquisitions.models import Acquisition
from apps.projects.services import active_devices, active_projects, audit, writer_lock
from apps.references.models import GoldenReference
from apps.references.publication import active_reference
from common.image_acquisition.exceptions import AcquisitionMissing
from common.image_acquisition.services import owned_acquisition
from common.private_evidence.storage import (
    EvidenceError,
    acquisition_files,
    digest,
    json_bytes,
    manifest,
    read_bundle,
    write_bundle,
)
from common.security.permissions import permitted

from .models import PanelInspection, PanelWorkspace, PreparedDevice


class WorkspaceConflict(ValueError):
    pass


def identifier(value):
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        raise ValidationError("Invalid record identity.") from None


def require_operator(user):
    if not user or not user.is_authenticated or not user.pk:
        raise PermissionDenied
    current = get_user_model().objects.filter(pk=user.pk, is_active=True).first()
    if not current or not permitted(current, "inspection"):
        raise PermissionDenied
    return current


def panel_name(value):
    if not isinstance(value, str):
        raise ValidationError("Enter a Panel ID.")
    value = value.strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", value):
        raise ValidationError("Panel ID must use 1–80 letters, digits, dots, underscores or hyphens.")
    return value, value.casefold()


def owned_workspace(user, workspace_id):
    user = require_operator(user)
    try:
        return PanelWorkspace.objects.select_related("project").get(pk=identifier(workspace_id), owner=user)
    except PanelWorkspace.DoesNotExist:
        raise PermissionDenied from None


def open_workspace(user, workspace_id, revision):
    workspace = owned_workspace(user, workspace_id)
    if type(revision) is not int or workspace.revision != revision or workspace.state != PanelWorkspace.State.OPEN:
        raise WorkspaceConflict("This workspace changed. Reload before continuing.")
    if not workspace.project.active:
        raise WorkspaceConflict("This project is archived. Start a workspace for an active project.")
    return workspace


def create_workspace(user, project_id, panel_id, creation_key):
    user = require_operator(user)
    project_id, creation_key = identifier(project_id), identifier(creation_key)
    panel_id, panel_key = panel_name(panel_id)
    with transaction.atomic():
        writer_lock()
        existing = PanelWorkspace.objects.filter(owner=user, creation_key=creation_key).first()
        if existing:
            if (existing.project_id, existing.panel_key) != (project_id, panel_key):
                raise WorkspaceConflict("This workspace identity was used for different panel information.")
            return existing
        if not active_projects().filter(pk=project_id).exists():
            raise ValidationError("Choose an active project.")
        if PanelInspection.objects.filter(project_id=project_id, panel_key=panel_key).exists():
            raise WorkspaceConflict("This Panel ID has already been submitted for the project.")
        workspace = PanelWorkspace.objects.create(owner=user, project_id=project_id, panel_id=panel_id,
                                                   panel_key=panel_key, creation_key=creation_key)
        audit(user, "panel.workspace_created", workspace.id)
        return workspace


def reference_binding(project_id, device_id):
    device_id = identifier(device_id)
    device = active_devices(project_id).filter(pk=device_id).first()
    if not device:
        raise ValidationError("Choose an active device in this project.")
    try:
        reference, contract = active_reference(project_id, device.id)
    except GoldenReference.DoesNotExist:
        raise ValidationError(f"{device.name} needs an active Golden Reference. Ask an administrator to use Inspection Setup.") from None
    except EvidenceError:
        raise ValidationError(f"{device.name} has an unverified Golden Reference. Ask an administrator to use Inspection Setup.") from None
    return device, reference, digest(json_bytes(contract))


def _binding_current(device, reference, sha256):
    # The caller verified the contract outside the write transaction. Check its recorded hash again.
    current = GoldenReference.objects.filter(pk=reference.id, device_id=device.id, project_id=device.project_id,
                                             state=GoldenReference.State.ACTIVE, version=reference.version).first()
    return bool(current and current.manifest.get("reference.json", {}).get("sha256") == sha256
                and active_devices(device.project_id).filter(
                    pk=device.id, name=device.name, mandatory=device.mandatory).exists())


def _prepared(workspace, prepared_id):
    try:
        return PreparedDevice.objects.get(pk=identifier(prepared_id), workspace=workspace,
                                          state=PreparedDevice.State.READY)
    except PreparedDevice.DoesNotExist:
        raise WorkspaceConflict("The prepared device changed. Reload the workspace.") from None


def _finish_promotion(user, prepared_id):
    item = PreparedDevice.objects.select_related("workspace", "device", "reference").get(pk=prepared_id)
    files = read_bundle("inspection-staged", item.id, item.manifest)
    if files["acquisition.json"] != json_bytes(item.acquisition):
        raise EvidenceError("Acquisition metadata failed integrity verification.")
    with transaction.atomic():
        writer_lock()
        workspace = open_workspace(user, item.workspace_id, item.expected_revision)
        item = PreparedDevice.objects.select_related("device", "reference").get(pk=item.id)
        if (item.state != PreparedDevice.State.PROMOTING
                or (item.device_name, item.mandatory, item.reference_version) != (
                    item.device.name, item.device.mandatory, item.reference.version)
                or not _binding_current(item.device, item.reference, item.reference_sha256)):
            raise WorkspaceConflict("The device or reference changed. Prepare the image again.")
        if item.replaces_id:
            previous = _prepared(workspace, item.replaces_id)
            if previous.device_id != item.device_id:
                raise WorkspaceConflict("The replacement device changed.")
            previous.state = PreparedDevice.State.SUPERSEDED
            previous.save(update_fields=["state"])
        elif PreparedDevice.objects.filter(workspace=workspace, device=item.device,
                                           state=PreparedDevice.State.READY).exists():
            raise WorkspaceConflict("This device is already prepared.")
        item.state = PreparedDevice.State.READY
        item.save(update_fields=["state"])
        workspace.revision += 1
        workspace.save(update_fields=["revision", "updated_at"])
        audit(user, "panel.device_prepared", item.id, workspace_id=str(workspace.id))
        return item


def stage_device(user, workspace_id, *, revision, device_id, acquisition_id, operation_key, replaces=None):
    user = require_operator(user)
    workspace = owned_workspace(user, workspace_id)
    device_id, acquisition_id, operation_key = map(identifier, (device_id, acquisition_id, operation_key))
    replaces = identifier(replaces) if replaces else None

    def existing():
        item = PreparedDevice.objects.filter(workspace=workspace, operation_key=operation_key).first()
        if item and (item.device_id, item.acquisition_id, item.replaces_id) != (device_id, acquisition_id, replaces):
            raise WorkspaceConflict("This operation identity belongs to a different image.")
        return item

    found = existing()
    if found:
        if found.state == PreparedDevice.State.PROMOTING:
            return _finish_promotion(user, found.id)
        return found
    open_workspace(user, workspace.id, revision)
    device, reference, sha256 = reference_binding(workspace.project_id, device_id)
    acquisition = owned_acquisition(user, acquisition_id)
    if acquisition.purpose != Acquisition.Purpose.INSPECTION:
        raise AcquisitionMissing("Acquisition not found.")
    output, files = acquisition_files(user, acquisition_id)
    metadata = json.loads(files["acquisition.json"])
    if metadata["acquisition_id"] != str(acquisition_id) or output.cropped_sha256 != digest(files["crop.png"]):
        raise EvidenceError("Acquisition identity failed verification.")
    with transaction.atomic():
        writer_lock()
        found = existing()
        if found:
            return found
        workspace = open_workspace(user, workspace.id, revision)
        if not _binding_current(device, reference, sha256):
            raise WorkspaceConflict("The device or reference changed. Reload the workspace.")
        if replaces:
            previous = _prepared(workspace, replaces)
            if previous.device_id != device.id:
                raise WorkspaceConflict("Choose the same device when replacing an image.")
        elif PreparedDevice.objects.filter(workspace=workspace, device=device, state=PreparedDevice.State.READY).exists():
            raise WorkspaceConflict("This device is already prepared. Use Replace image.")
        item = PreparedDevice.objects.create(workspace=workspace, device=device, reference=reference,
                                             device_name=device.name, reference_version=reference.version,
                                             reference_sha256=sha256, mandatory=device.mandatory,
                                             acquisition_id=acquisition_id, acquisition=metadata,
                                             manifest=manifest(files), operation_key=operation_key,
                                             replaces_id=replaces, expected_revision=revision)
        audit(user, "panel.device_promoting", item.id, workspace_id=str(workspace.id))
    write_bundle("inspection-staged", item.id, files)
    return _finish_promotion(user, item.id)


def rebind_device(user, workspace_id, prepared_id, *, revision, device_id):
    workspace = open_workspace(user, workspace_id, revision)
    item = _prepared(workspace, prepared_id)
    device, reference, sha256 = reference_binding(workspace.project_id, device_id)
    read_bundle("inspection-staged", item.id, item.manifest)
    with transaction.atomic():
        writer_lock()
        workspace = open_workspace(user, workspace_id, revision)
        item = _prepared(workspace, prepared_id)
        if not _binding_current(device, reference, sha256):
            raise WorkspaceConflict("The device or reference changed. Reload the workspace.")
        if PreparedDevice.objects.filter(workspace=workspace, device=device, state=PreparedDevice.State.READY).exclude(
                pk=item.id).exists():
            raise WorkspaceConflict("This device is already prepared.")
        item.device, item.reference, item.reference_sha256 = device, reference, sha256
        item.device_name, item.reference_version, item.mandatory = device.name, reference.version, device.mandatory
        item.save(update_fields=["device", "reference", "reference_sha256", "device_name", "reference_version",
                                 "mandatory"])
        workspace.revision += 1
        workspace.save(update_fields=["revision", "updated_at"])
        audit(user, "panel.device_rebound", item.id, workspace_id=str(workspace.id),
              reference_id=str(reference.id))
        return item


def remove_device(user, workspace_id, prepared_id, *, revision):
    with transaction.atomic():
        writer_lock()
        workspace = open_workspace(user, workspace_id, revision)
        item = _prepared(workspace, prepared_id)
        item.state = PreparedDevice.State.REMOVED
        item.save(update_fields=["state"])
        workspace.revision += 1
        workspace.save(update_fields=["revision", "updated_at"])
        audit(user, "panel.device_removed", item.id, workspace_id=str(workspace.id))


def readiness(user, workspace_id, *, verify_evidence=False):
    workspace = owned_workspace(user, workspace_id)
    issues, eligible, mandatory = [], [], []
    if not workspace.project.active:
        issues.append("The project is archived.")
    devices = list(active_devices(workspace.project_id))
    for device in devices:
        if device.mandatory:
            mandatory.append(device)
        try:
            _, reference, sha256 = reference_binding(workspace.project_id, device.id)
            eligible.append((device, reference, sha256))
        except ValidationError as exc:
            if device.mandatory:
                issues.extend(exc.messages)
    bindings = {device.id: (device, reference, sha) for device, reference, sha in eligible}
    staged = list(PreparedDevice.objects.filter(workspace=workspace, state=PreparedDevice.State.READY)
                  .select_related("device", "reference"))
    staged_ids = {item.device_id for item in staged}
    missing = [device for device in mandatory if device.id not in staged_ids]
    for item in staged:
        binding = bindings.get(item.device_id)
        if not binding:
            issues.append(f"{item.device_name} is no longer eligible. Remove or reassign it.")
        elif (item.reference_id, item.reference_version, item.reference_sha256, item.mandatory, item.device_name) != (
                binding[1].id, binding[1].version, binding[2], binding[0].mandatory, binding[0].name):
            issues.append(f"{item.device_name} has a changed binding. Revalidate it explicitly.")
        if verify_evidence:
            try:
                files = read_bundle("inspection-staged", item.id, item.manifest)
                if files["acquisition.json"] != json_bytes(item.acquisition):
                    raise EvidenceError("Metadata mismatch.")
            except EvidenceError:
                issues.append(f"{item.device_name} evidence failed verification. Replace the image.")
    if missing:
        issues.append("Prepare every missing mandatory device.")
    if not staged:
        issues.append("Prepare at least one device.")
    return {"workspace": workspace, "eligible": eligible, "mandatory": mandatory, "staged": staged,
            "missing": missing, "issues": issues, "ready": not issues}
