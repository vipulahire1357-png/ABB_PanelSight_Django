from django.conf import settings
from django.core.files.uploadhandler import FileUploadHandler, StopUpload

from .routes import upload_purpose


class BoundedUploadHandler(FileUploadHandler):
    """Count actual file bytes before Django's memory or temporary-file handlers."""
    chunk_size = 64 * 1024

    def new_file(self, *args, **kwargs):
        super().new_file(*args, **kwargs)
        self.received = 0
        self.limit = (settings.IMAGE_MAX_BYTES if upload_purpose(self.request.path_info)
                      else settings.MAX_REQUEST_BYTES)

    def receive_data_chunk(self, raw_data, start):
        self.received += len(raw_data)
        if self.received > self.limit:
            self.request.image_upload_exceeded = True
            raise StopUpload(connection_reset=True)
        return raw_data

    def file_complete(self, file_size):
        return None
