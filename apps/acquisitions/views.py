import json
import logging
from functools import wraps

from django.http import FileResponse, JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from common.image_acquisition.exceptions import (
    AcquisitionError,
    AcquisitionMissing,
    ImageLimitError,
)
from common.image_acquisition.routes import PURPOSES
from common.image_acquisition.services import (
    create_acquisition,
    image_file,
    prepare_acquisition,
    read_upload,
)
from common.security.permissions import permitted

logger = logging.getLogger("panelsight.acquisitions")


def api_view(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({"error": "Authentication required."}, status=401)
        try:
            return view(request, *args, **kwargs)
        except AcquisitionError as exc:
            return JsonResponse({"error": str(exc), "code": exc.code}, status=exc.status)
        except OSError:
            logger.error("Acquisition storage unavailable")
            return JsonResponse({"error": "Image storage is temporarily unavailable."}, status=503)
    return wrapped


@require_POST
@api_view
def upload(request, purpose):
    if purpose not in PURPOSES or not permitted(request.user, PURPOSES[purpose]):
        return JsonResponse({"error": "Access denied."}, status=403)
    files = request.FILES
    if getattr(request, "image_upload_exceeded", False):
        raise ImageLimitError("Image exceeds the configured byte limit.")
    if "image" not in files or len(files) != 1:
        raise AcquisitionError("Select one image.")
    item = create_acquisition(request.user, purpose, request.POST.get("method", ""),
                              read_upload(files["image"]))
    return JsonResponse({
        "acquisition_id": str(item.id), "source": item.source, "status": item.status,
        "preview_url": reverse("acquisition_image", args=[item.id, "normalized"]),
    }, status=201)


@require_POST
@api_view
def prepare(request, ident):
    if request.content_type != "application/json":
        raise AcquisitionError("Provide the crop as JSON.")
    try:
        data = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        raise AcquisitionError("Provide a valid JSON crop.") from None
    if not isinstance(data, dict) or set(data) != {"crop"}:
        raise AcquisitionError("Provide a crop.")
    output = prepare_acquisition(request.user, ident, data["crop"])
    return JsonResponse({"output": output, "crop_url": reverse("acquisition_image", args=[ident, "crop"])})


@require_GET
@api_view
def image(request, ident, variant):
    if variant not in {"original", "normalized", "crop"}:
        raise AcquisitionMissing("Image not found.")
    path = image_file(request.user, ident, variant)
    response = FileResponse(path.open("rb"), content_type=(
        "application/octet-stream" if variant == "original" else "image/png"
    ), as_attachment=variant == "original", filename="original.bin" if variant == "original" else None)
    response["X-Content-Type-Options"] = "nosniff"
    return response
