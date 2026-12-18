from django.conf import settings
from django.http import HttpResponse
from django.utils.cache import patch_cache_control


class RequestSizeMiddleware:
    """Reject oversized declared request bodies before application views read them."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        length = request.META.get("CONTENT_LENGTH", "")
        if length:
            try:
                size = int(length)
            except ValueError:
                return HttpResponse("Invalid request.", status=400)
            if size < 0:
                return HttpResponse("Invalid request.", status=400)
            if size > settings.MAX_REQUEST_BYTES:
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
