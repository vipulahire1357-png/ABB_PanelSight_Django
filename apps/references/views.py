import json
import uuid
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.core.paginator import Paginator
from django.db import DatabaseError, transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from apps.inspections.local_worker import local_worker_available, wake_local_worker
from apps.projects.models import ConfiguredDevice
from apps.projects.services import (
    active_devices,
    active_projects,
    create_device,
    create_project,
    historical_projects,
    require_admin,
    set_project_active,
    update_device,
)
from common.image_acquisition.exceptions import AcquisitionError
from common.security.permissions import require_capability

from .evidence import EvidenceError, read_file
from .forms import DeviceForm, GenerateForm, ProjectForm
from .generation import (
    Conflict,
    create_draft,
    discard_draft,
    live_config,
    load_result,
    owned_draft,
    queue_generation,
    save_review,
)
from .models import GoldenReference as Reference
from .models import GoldenReferenceDraft as Draft
from .publication import (
    approve_review,
    clone_reference,
    set_reference_active,
    submit_reference,
    verified_reference,
)
from .review import required_resolutions, reviewed_annotation


def admin_view(view):
    @require_capability("setup")
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        require_admin(request.user)
        try:
            return view(request, *args, **kwargs)
        except (EvidenceError, OSError):
            return HttpResponse("Evidence is temporarily unavailable or failed integrity verification.", status=503)
    return wrapped


def error_text(exc):
    if isinstance(exc, ValidationError):
        return " ".join(exc.messages)
    if isinstance(exc, (Conflict, EvidenceError, AcquisitionError)):
        return str(exc)
    return "The operation could not be completed. Check the selected records and try again."


def action(view):
    @admin_view
    @require_POST
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except (ValidationError, Conflict, EvidenceError, AcquisitionError, ObjectDoesNotExist,
                DatabaseError, OSError, ValueError) as exc:
            messages.error(request, error_text(exc))
            if "draft_id" in kwargs:
                return redirect("reference_draft", draft_id=kwargs["draft_id"])
            return redirect("setup")
    return wrapped


def form_data(form_class, data):
    form = form_class(data)
    if not form.is_valid():
        raise ValidationError("Check the required fields and their length limits.")
    return form.cleaned_data


def optional_uuid(value):
    try:
        return uuid.UUID(str(value)) if value else None
    except (ValueError, TypeError):
        return None


def generation_status():
    try:
        live_config()
        return True, ""
    except ValidationError as exc:
        return False, " ".join(exc.messages)


def generation_available():
    return generation_status()[0]


@admin_view
@require_GET
def setup(request):
    live_enabled, generation_message = generation_status()
    projects = active_projects()
    selected = optional_uuid(request.GET.get("project"))
    project = projects.filter(pk=selected).first() if selected else None
    project = project or projects.first()
    devices = ConfiguredDevice.objects.filter(project=project) if project else ConfiguredDevice.objects.none()
    selected_device = optional_uuid(request.GET.get("device"))
    historical = request.GET.get("historical") == "1"
    refs = Reference.objects.filter(state__in=[Reference.State.ACTIVE, Reference.State.RETIRED]).select_related(
        "project", "device", "submitted_by")
    if not historical:
        refs = refs.filter(state=Reference.State.ACTIVE, project__archived_at__isnull=True)
    filter_project = optional_uuid(request.GET.get("filter_project"))
    filter_device = optional_uuid(request.GET.get("filter_device"))
    if filter_project:
        refs = refs.filter(project_id=filter_project)
    if filter_device:
        refs = refs.filter(device_id=filter_device)
    status = request.GET.get("status", "")
    if historical and status in {Reference.State.ACTIVE, Reference.State.RETIRED}:
        refs = refs.filter(state=status)
    search = request.GET.get("q", "").strip()[:120]
    if search:
        from django.db.models import Q
        refs = refs.filter(Q(project__name__icontains=search) | Q(device_name__icontains=search)
                           | Q(device_id_text__icontains=search))
    page = Paginator(refs, 20).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    filter_devices = ConfiguredDevice.objects.all()
    if filter_project:
        filter_devices = filter_devices.filter(project_id=filter_project)
    if not historical:
        filter_devices = filter_devices.filter(project__archived_at__isnull=True)
    return render(request, "references/setup.html", {
        "page": {"name": "setup", "title": "Inspection Setup"}, "projects": projects,
        "all_projects": historical_projects() if historical else projects, "project": project,
        "devices": devices, "selectable_devices": active_devices(project.id) if project else [],
        "selected_device": selected_device, "filter_devices": filter_devices,
        "filter_project": filter_project, "filter_device": filter_device, "historical": historical,
        "status_filter": status, "search": search, "references": page, "filter_query": query.urlencode(),
        "creation_key": uuid.uuid4(),
        "drafts": Draft.objects.filter(owner=request.user).exclude(state=Draft.State.DISCARDED).select_related(
            "project", "device")[:20],
        "live_enabled": live_enabled, "generation_message": generation_message,
        "image_max_bytes": settings.IMAGE_MAX_BYTES,
        "image_min_crop": settings.IMAGE_MIN_CROP_SIDE,
    })


@action
def project_create(request):
    data = form_data(ProjectForm, request.POST)
    project = create_project(request.user, **data)
    messages.success(request, "Project created.")
    return redirect(f"/inspection-setup/?project={project.id}")


@action
def project_state(request, project_id):
    active = request.POST.get("active")
    if active not in {"0", "1"} or request.POST.get("confirm") != "yes":
        raise ValidationError("Confirm the project lifecycle action.")
    project = set_project_active(request.user, project_id, active=active == "1")
    messages.success(request, "Project reactivated." if active == "1" else "Project archived.")
    return redirect(f"/inspection-setup/?project={project.id}" if active == "1"
                    else "/inspection-setup/?historical=1")


@action
def device_create(request):
    data = form_data(DeviceForm, request.POST)
    device = create_device(request.user, data.pop("project"), **data)
    messages.success(request, "Device configured.")
    return redirect(f"/inspection-setup/?project={device.project_id}&device={device.id}")


@action
def device_state(request, device_id):
    if request.POST.get("active") not in {"0", "1"}:
        raise ValidationError("Choose a valid device status.")
    device = update_device(request.user, device_id, active=request.POST["active"] == "1",
                           mandatory=request.POST.get("mandatory") == "on")
    messages.success(request, "Device settings updated.")
    return redirect(f"/inspection-setup/?project={device.project_id}")


@action
def generate(request):
    live_config()
    data = form_data(GenerateForm, request.POST)
    draft, created = create_draft(request.user, project_id=data["project"], device_id=data["device"],
                                  acquisition_id=data["acquisition"], description=data["description"],
                                  creation_key=data["creation_key"])
    if created:
        queue_generation(request.user, draft.id, draft.revision)
        messages.success(request, "Reference generation queued.")
    return redirect("reference_draft", draft_id=draft.id)


@admin_view
@require_GET
def draft_detail(request, draft_id):
    draft = owned_draft(request.user, draft_id)
    result = None
    resolutions = {}
    if draft.current_attempt_id:
        result, _ = load_result(draft)
        resolutions = required_resolutions(result)
    return render(request, "references/draft.html", {
        "draft": draft, "result": result, "resolutions": resolutions,
        "review_data": draft.review, "live_enabled": generation_available(),
        "local_worker_available": local_worker_available(),
    })


@admin_view
@require_GET
def draft_status(request, draft_id):
    draft = owned_draft(request.user, draft_id)
    return JsonResponse({"state": draft.state, "revision": draft.revision})


@admin_view
@require_POST
def review_save(request, draft_id):
    try:
        if request.content_type != "application/json":
            raise ValueError("Provide a JSON review.")
        data = json.loads(request.body)
        if (not isinstance(data, dict) or set(data) != {"revision", "review", "reason"}
                or type(data["revision"]) is not int):
            raise ValueError("Invalid review request.")
        draft = save_review(request.user, draft_id, data["revision"], data["review"], data["reason"])
        return JsonResponse({"revision": draft.revision, "review": draft.review})
    except Conflict as exc:
        return JsonResponse({"error": str(exc)}, status=409)
    except (ValueError, ValidationError, EvidenceError) as exc:
        return JsonResponse({"error": error_text(exc) if not isinstance(exc, ValueError) else str(exc)}, status=400)


def revision_from(request):
    try:
        revision = int(request.POST.get("revision", ""))
        if revision < 1:
            raise ValueError
        return revision
    except ValueError:
        raise ValidationError("Reload the current draft revision.") from None


@action
def draft_action(request, draft_id):
    revision = revision_from(request)
    operation = request.POST.get("operation")
    if operation == "generate":
        queue_generation(request.user, draft_id, revision, acknowledge_unknown=request.POST.get("reconciled") == "yes",
                         reconciliation_note=request.POST.get("reconciliation_note", ""))
        messages.success(request, "Generation queued.")
    elif operation == "resume":
        draft = owned_draft(request.user, draft_id)
        live_config()
        if (not local_worker_available() or draft.revision != revision
                or draft.state not in {Draft.State.QUEUED, Draft.State.PROCESSING}):
            raise ValidationError("Reload the draft before resuming the local worker.")
        transaction.on_commit(wake_local_worker)
        messages.success(request, "Local worker resumed. Existing attempts are preserved.")
    elif operation == "approve":
        approve_review(request.user, draft_id, revision, confirmed=request.POST.get("confirm") == "yes")
        messages.success(request, "Review confirmed. The reference is ready to submit.")
    elif operation == "submit":
        reference = submit_reference(request.user, draft_id, revision, confirmed=request.POST.get("confirm") == "yes")
        messages.success(request, "Golden Reference submitted.")
        return redirect("reference_detail", reference_id=reference.id)
    elif operation == "discard":
        discard_draft(request.user, draft_id, revision)
        messages.success(request, "Draft discarded. Evidence was retained.")
        return redirect("setup")
    else:
        raise ValidationError("Unknown draft action.")
    return redirect("reference_draft", draft_id=draft_id)


@admin_view
@require_GET
def reference_detail(request, reference_id):
    reference = get_object_or_404(Reference.objects.select_related("project", "device", "submitted_by"),
                                  pk=reference_id, state__in=[Reference.State.ACTIVE, Reference.State.RETIRED])
    contract, _ = verified_reference(reference)
    return render(request, "references/detail.html", {"reference": reference, "contract": contract,
                                                      "creation_key": uuid.uuid4()})


@action
def reference_action(request, reference_id):
    operation = request.POST.get("operation")
    if operation == "clone":
        draft = clone_reference(request.user, reference_id, request.POST.get("creation_key"))
        return redirect("reference_draft", draft_id=draft.id)
    if operation not in {"activate", "retire"} or request.POST.get("confirm") != "yes":
        raise ValidationError("Confirm the reference lifecycle action.")
    set_reference_active(request.user, reference_id, active=operation == "activate")
    messages.success(request, "Reference status updated.")
    return redirect("reference_detail", reference_id=reference_id)


def private_image(data, *, attachment=False):
    response = HttpResponse(data, content_type="application/octet-stream" if attachment else "image/png")
    if attachment:
        response["Content-Disposition"] = 'attachment; filename="original.bin"'
    response["X-Content-Type-Options"] = "nosniff"
    return response


@admin_view
@require_GET
def draft_image(request, draft_id, variant):
    draft = owned_draft(request.user, draft_id)
    if variant == "crop":
        data = read_file("drafts", draft.id, draft.base_manifest, "crop.png")
    elif variant == "ai" and draft.current_attempt_id:
        data = read_file("attempts", draft.current_attempt_id, draft.current_attempt.manifest, "annotation.png")
    elif variant == "review" and draft.current_attempt_id:
        result, _ = load_result(draft)
        crop = read_file("drafts", draft.id, draft.base_manifest, "crop.png")
        data = reviewed_annotation(crop, result, draft.review)
    else:
        raise Http404
    return private_image(data)


@admin_view
@require_GET
def reference_image(request, reference_id, variant):
    reference = get_object_or_404(Reference, pk=reference_id,
                                  state__in=[Reference.State.ACTIVE, Reference.State.RETIRED])
    names = {"original": "original.bin", "normalized": "normalized.png", "crop": "crop.png",
             "ai": "ai-annotation.png", "review": "annotation.png"}
    if variant not in names:
        raise Http404
    data = read_file("references", reference.id, reference.manifest, names[variant])
    return private_image(data, attachment=variant == "original")
