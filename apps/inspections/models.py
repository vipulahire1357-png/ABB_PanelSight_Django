"""Panel preparation, immutable submissions and durable perception attempts."""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.projects.models import ConfiguredDevice, Project
from apps.references.models import GoldenReference


class PanelWorkspace(models.Model):
    class State(models.TextChoices):
        OPEN = "open"
        SUBMITTED = "submitted"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    creation_key = models.UUIDField()
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="+")
    panel_id = models.CharField(max_length=80)
    panel_key = models.CharField(max_length=80)
    state = models.CharField(max_length=16, choices=State.choices, default=State.OPEN)
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["owner", "creation_key"], name="unique_panel_workspace_key")]

    def save(self, *args, **kwargs):
        if not self._state.adding and (not kwargs.get("update_fields") or
                set(kwargs["update_fields"]) - {"state", "revision", "updated_at"}):
            raise ValueError("Workspace panel identity is immutable.")
        return super().save(*args, **kwargs)


class PreparedDevice(models.Model):
    class State(models.TextChoices):
        PROMOTING = "promoting"
        READY = "ready"
        SUPERSEDED = "superseded"
        REMOVED = "removed"
        ABANDONED = "abandoned"
        ATTACHED = "attached"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    operation_key = models.UUIDField()
    workspace = models.ForeignKey(PanelWorkspace, on_delete=models.PROTECT, related_name="prepared_devices")
    device = models.ForeignKey(ConfiguredDevice, on_delete=models.PROTECT, related_name="+")
    reference = models.ForeignKey(GoldenReference, on_delete=models.PROTECT, related_name="+")
    device_name = models.CharField(max_length=120)
    reference_version = models.PositiveIntegerField()
    reference_sha256 = models.CharField(max_length=64)
    mandatory = models.BooleanField()
    acquisition_id = models.UUIDField()
    acquisition = models.JSONField(default=dict)
    manifest = models.JSONField(default=dict)
    replaces = models.ForeignKey("self", null=True, on_delete=models.PROTECT, related_name="+")
    expected_revision = models.PositiveIntegerField()
    state = models.CharField(max_length=16, choices=State.choices, default=State.PROMOTING, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["workspace", "operation_key"], name="unique_staging_operation"),
            models.UniqueConstraint(fields=["workspace", "device"], condition=Q(state="ready"),
                                    name="unique_ready_workspace_device"),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding and self.pk:
            previous = type(self).objects.filter(pk=self.pk).values_list("state", flat=True).first()
            if previous == self.State.ATTACHED:
                raise ValueError("Submitted device evidence is immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Prepared evidence cannot be deleted.")


class PanelInspection(models.Model):
    class State(models.TextChoices):
        QUEUED = "queued"
        PROCESSING = "processing"
        COMPLETE = "complete"
        ATTENTION = "attention"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.OneToOneField(PanelWorkspace, on_delete=models.PROTECT, related_name="inspection")
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="+")
    inspector = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    panel_id = models.CharField(max_length=80)
    panel_key = models.CharField(max_length=80)
    sequence = models.PositiveIntegerField(default=1)
    expectations = models.JSONField(default=list)
    state = models.CharField(max_length=16, choices=State.choices, default=State.QUEUED, db_index=True)
    submitted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["project", "panel_key", "sequence"],
                                               name="unique_physical_panel_sequence")]

    def save(self, *args, **kwargs):
        if not self._state.adding and set(kwargs.get("update_fields") or ()) != {"state"}:
            raise ValueError("Panel submission content is immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Panel submissions cannot be deleted.")


class DeviceInspection(models.Model):
    class State(models.TextChoices):
        QUEUED = "queued"
        PROCESSING = "processing"
        COMPLETE = "complete"
        PARTIAL = "partial"
        REVIEW = "review_required"
        ERROR = "error"
        UNKNOWN = "unknown"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    panel = models.ForeignKey(PanelInspection, on_delete=models.PROTECT, related_name="devices")
    prepared = models.OneToOneField(PreparedDevice, on_delete=models.PROTECT, related_name="+")
    device = models.ForeignKey(ConfiguredDevice, on_delete=models.PROTECT, related_name="+")
    device_name = models.CharField(max_length=120)
    reference = models.ForeignKey(GoldenReference, on_delete=models.PROTECT, related_name="+")
    reference_version = models.PositiveIntegerField()
    reference_sha256 = models.CharField(max_length=64)
    mandatory = models.BooleanField()
    acquisition_id = models.UUIDField()
    acquisition = models.JSONField(default=dict)
    evidence_manifest = models.JSONField(default=dict)
    state = models.CharField(max_length=20, choices=State.choices, default=State.QUEUED, db_index=True)
    current_attempt = models.ForeignKey("DeviceInspectionAttempt", null=True, on_delete=models.PROTECT,
                                        related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["panel", "device"], name="unique_panel_device_inspection")]

    @property
    def processing_label(self):
        return {
            self.State.QUEUED: "Queued",
            self.State.PROCESSING: "Processing",
            self.State.COMPLETE: "Perception complete",
            self.State.PARTIAL: "Partial perception",
            self.State.REVIEW: "Review required",
            self.State.ERROR: "Technical error",
            self.State.UNKNOWN: "Outcome unknown",
        }[self.state]

    def save(self, *args, **kwargs):
        if not self._state.adding and set(kwargs.get("update_fields") or ()) - {"state", "current_attempt"}:
            raise ValueError("Device submission content is immutable.")
        if not self._state.adding and not kwargs.get("update_fields"):
            raise ValueError("Device submission content is immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Device submissions cannot be deleted.")


class DeviceInspectionAttempt(models.Model):
    class State(models.TextChoices):
        QUEUED = "queued"
        PROCESSING = "processing"
        COMPLETE = "complete"
        PARTIAL = "partial"
        REVIEW = "review_required"
        ERROR = "error"
        UNKNOWN = "unknown"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    inspection = models.ForeignKey(DeviceInspection, on_delete=models.PROTECT, related_name="attempts")
    sequence = models.PositiveIntegerField()
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    state = models.CharField(max_length=20, choices=State.choices, default=State.QUEUED, db_index=True)
    manifest = models.JSONField(default=dict)
    provenance = models.JSONField(default=dict)
    error_code = models.CharField(max_length=80, blank=True)
    reconciliation_note = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["inspection", "sequence"], name="unique_device_attempt_sequence"),
            models.UniqueConstraint(fields=["inspection"], condition=Q(state__in=["queued", "processing"]),
                                    name="one_inflight_device_attempt"),
        ]
        indexes = [models.Index(fields=["state", "created_at"], name="device_attempt_queue_idx")]
