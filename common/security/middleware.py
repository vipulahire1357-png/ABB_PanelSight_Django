from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.utils.cache import patch_cache_control

from common.image_acquisition.routes import upload_purpose
from common.security.permissions import permitted


class RequestSizeMiddleware:
    """Reject oversized declared request bodies before application views read them."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        purpose = upload_purpose(request.path_info) if request.method == "POST" else None
        if purpose:
            if not request.user.is_authenticated:
                return JsonResponse({"error": "Authentication required."}, status=401)
            if not permitted(request.user, purpose):
                return JsonResponse({"error": "Access denied."}, status=403)
        limit = settings.IMAGE_MAX_BYTES + 1024 * 1024 if purpose else settings.MAX_REQUEST_BYTES
        length = request.META.get("CONTENT_LENGTH", "")
        if length:
            try:
                size = int(length)
            except ValueError:
                return HttpResponse("Invalid request.", status=400)
            if size < 0:
                return HttpResponse("Invalid request.", status=400)
            if size > limit:
                if purpose:
                    return JsonResponse({"error": "Image request exceeds the size limit."}, status=413)
                return HttpResponse("Request too large.", status=413)
        return self.get_response(request)


class PrivateResponseMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if not request.path.startswith("/static/"):
            patch_cache_control(response, private=True, no_store=True)
        return response
