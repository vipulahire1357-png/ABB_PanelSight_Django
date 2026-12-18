"""Panel preparation and processing progress. All evidence is owner-scoped."""

import json
import uuid
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import DatabaseError, transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from apps.projects.services import active_projects
from common.image_acquisition.exceptions import AcquisitionError
from common.private_evidence.storage import EvidenceError, read_file
from common.security.permissions import require_capability

from .jobs import retry_device
from .local_worker import local_worker_available, wake_local_worker
from .models import DeviceInspection, PanelWorkspace, PreparedDevice
from .submissions import inspection_live_config, owned_panel, submit_panel
from .workspaces import (
    WorkspaceConflict,
    create_workspace,
    owned_workspace,
    readiness,
    rebind_device,
    remove_device,
    require_operator,
    stage_device,
)


def live_available():
    try:
        inspection_live_config()
        return True
    except ValidationError:
        return False


def error_message(exc):
    if isinstance(exc, ValidationError):
        return " ".join(exc.messages)
    if isinstance(exc, (WorkspaceConflict, AcquisitionError, EvidenceError)):
        return str(exc)
    return "The operation could not be completed. Reload and try again."


def json_action(view):
    @require_capability("inspection")
    @require_POST
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        require_operator(request.user)
        try:
            if request.content_type != "application/json":
                return JsonResponse({"error": "JSON is required."}, status=400)
            data = json.loads(request.body)
            if not isinstance(data, dict):
                raise ValueError
            return JsonResponse(view(request, data, *args, **kwargs))
        except (WorkspaceConflict, ValidationError, AcquisitionError, EvidenceError,
                ObjectDoesNotExist, DatabaseError, OSError, ValueError, TypeError) as exc:
            status = 409 if isinstance(exc, WorkspaceConflict) else 400
            return JsonResponse({"error": error_message(exc)}, status=status)
    return wrapped


@require_capability("inspection")
@require_GET
def home(request):
    user = require_operator(request.user)
    return render(request, "inspections/home.html", {
        "projects": active_projects(), "creation_key": uuid.uuid4(),
        "workspaces": PanelWorkspace.objects.filter(owner=user, state=PanelWorkspace.State.OPEN)
        .select_related("project").order_by("-updated_at")[:15],
    })


@require_capability("inspection")
@require_POST
def workspace_create(request):
    try:
        workspace = create_workspace(request.user, request.POST.get("project"), request.POST.get("panel_id"),
                                     request.POST.get("creation_key"))
        return redirect("panel_workspace", workspace_id=workspace.id)
    except (WorkspaceConflict, ValidationError) as exc:
        messages.error(request, error_message(exc))
        return redirect("inspection")


@require_capability("inspection")
@require_GET
def workspace_detail(request, workspace_id):
    state = readiness(request.user, workspace_id, verify_evidence=True)
    workspace = state["workspace"]
    if workspace.state == PanelWorkspace.State.SUBMITTED:
        return redirect("panel_progress", panel_id=workspace.inspection.id)
    replace = None
    if request.GET.get("replace"):
        replace = next((item for item in state["staged"] if str(item.id) == request.GET["replace"]), None)
        if not replace:
            raise Http404
    staged_ids = {item.device_id for item in state["staged"]}
    available = [d for d, _, _ in state["eligible"] if d.id not in staged_ids]
    if replace:
        available = [d for d, _, _ in state["eligible"] if d.id == replace.device_id]
    rows = [{"item": item, "current_eligible": any(d.id == item.device_id for d, _, _ in state["eligible"]),
             "choices": [d for d, _, _ in state["eligible"]
                         if d.id == item.device_id or d.id not in staged_ids]}
            for item in state["staged"]]
    return render(request, "inspections/workspace.html", {
        **state, "rows": rows, "available": available, "replace": replace,
        "page": {"name": "inspection"},
        "stage_key": uuid.uuid4(),
        "image_max_bytes": settings.IMAGE_MAX_BYTES, "image_min_crop": settings.IMAGE_MIN_CROP_SIDE,
        "mandatory_count": len(state["mandatory"]),
        "prepared_mandatory_count": len(state["mandatory"]) - len(state["missing"]),
        "live_enabled": live_available(),
    })


@json_action
def workspace_action(request, data, workspace_id):
    action, revision = data.get("action"), data.get("revision")
    if action == "stage":
        item = stage_device(request.user, workspace_id, revision=revision, device_id=data.get("device"),
                            acquisition_id=data.get("acquisition"), operation_key=data.get("operation_key"),
                            replaces=data.get("replaces"))
        if item.state != PreparedDevice.State.READY:
            raise WorkspaceConflict("Image promotion is incomplete. Reload or contact the operator.")
    elif action in {"rebind", "revalidate"}:
        rebind_device(request.user, workspace_id, data.get("prepared"), revision=revision,
                      device_id=data.get("device"))
    elif action == "remove":
        remove_device(request.user, workspace_id, data.get("prepared"), revision=revision)
    elif action == "submit":
        panel = submit_panel(request.user, workspace_id, revision=revision)
        return {"url": reverse("panel_progress", args=[panel.id])}
    else:
        raise ValueError
    return {"url": reverse("panel_workspace", args=[workspace_id])}


@require_capability("inspection")
@require_GET
def prepared_image(request, workspace_id, prepared_id):
    workspace = owned_workspace(request.user, workspace_id)
    try:
        item = PreparedDevice.objects.get(pk=prepared_id, workspace=workspace,
                                          state__in=[PreparedDevice.State.READY, PreparedDevice.State.ATTACHED])
        data = read_file("inspection-staged", item.id, item.manifest, "crop.png")
    except PreparedDevice.DoesNotExist:
        raise Http404 from None
    except EvidenceError:
        return HttpResponse("Evidence failed integrity verification.", status=503)
    return HttpResponse(data, content_type="image/png")


def progress_data(panel):
    devices = list(panel.devices.select_related("current_attempt").order_by("device_name"))
    counts = {
        "queued": sum(d.state == DeviceInspection.State.QUEUED for d in devices),
        "processing": sum(d.state == DeviceInspection.State.PROCESSING for d in devices),
        "completed": sum(d.state in {DeviceInspection.State.COMPLETE, DeviceInspection.State.PARTIAL,
                                     DeviceInspection.State.REVIEW} for d in devices),
        "attention": sum(d.state in {DeviceInspection.State.PARTIAL, DeviceInspection.State.REVIEW,
                                     DeviceInspection.State.UNKNOWN} for d in devices),
        "errors": sum(d.state == DeviceInspection.State.ERROR for d in devices),
    }
    return devices, counts


@require_capability("inspection")
@require_GET
def panel_progress(request, panel_id):
    panel = owned_panel(request.user, panel_id)
    devices, counts = progress_data(panel)
    return render(request, "inspections/progress.html", {
        "panel": panel, "devices": devices, "counts": counts, "live_enabled": live_available(),
        "local_worker_available": local_worker_available(),
    })


@require_capability("inspection")
@require_GET
def panel_status(request, panel_id):
    panel = owned_panel(request.user, panel_id)
    devices, counts = progress_data(panel)
    return JsonResponse({"state": panel.state, "counts": counts,
                         "devices": [{"id": str(d.id), "state": d.state} for d in devices]})


@require_capability("inspection")
@require_POST
def panel_resume(request, panel_id):
    panel = owned_panel(request.user, panel_id)
    try:
        inspection_live_config()
        if not local_worker_available() or panel.state not in {panel.State.QUEUED, panel.State.PROCESSING}:
            raise ValidationError("The local worker cannot be resumed for this panel.")
        transaction.on_commit(wake_local_worker)
        messages.success(request, "Local worker resumed. Existing attempts are preserved.")
    except ValidationError as exc:
        messages.error(request, error_message(exc))
    return redirect("panel_progress", panel_id=panel.id)


@json_action
def panel_retry(request, data, panel_id, device_id):
    retry_device(request.user, panel_id, device_id, data.get("attempt"),
                 acknowledge_unknown=data.get("acknowledge") is True, reconciliation_note=data.get("note", ""))
    return {"url": reverse("panel_progress", args=[panel_id])}
