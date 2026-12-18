import uuid

from django.conf import settings
from django.db import models


class Acquisition(models.Model):
    class Purpose(models.TextChoices):
        SETUP = "setup", "Inspection Setup"
        INSPECTION = "inspection", "Inspection"

    class Status(models.TextChoices):
        STAGING = "staging", "Staging"
        UPLOADED = "uploaded", "Uploaded"
        PREPARED = "prepared", "Prepared"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    purpose = models.CharField(max_length=16, choices=Purpose.choices)
    method = models.CharField(max_length=16)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.UPLOADED)
    source = models.JSONField(default=dict)
    output = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)
