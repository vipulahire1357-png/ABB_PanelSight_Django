import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.projects.models import ConfiguredDevice, Project


class GoldenReferenceDraft(models.Model):
    class State(models.TextChoices):
        PROMOTING = "promoting"
        PREPARED = "prepared"
        QUEUED = "queued"
        PROCESSING = "processing"
        REVIEW = "review", "Review required"
        READY = "ready", "Ready for submission"
        ERROR = "error"
        UNKNOWN = "unknown", "Outcome unknown"
        SUBMITTING = "submitting"
        SUBMITTED = "submitted"
        DISCARDED = "discarded"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    creation_key = models.UUIDField()
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="reference_drafts")
    device = models.ForeignKey(ConfiguredDevice, on_delete=models.PROTECT, related_name="drafts")
    based_on = models.ForeignKey("GoldenReference", null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="derived_drafts")
    acquisition_id = models.UUIDField()
    acquisition = models.JSONField(default=dict)
    base_manifest = models.JSONField(default=dict)
    description = models.TextField(blank=True)
    state = models.CharField(max_length=16, choices=State.choices, default=State.PROMOTING, db_index=True)
    revision = models.PositiveIntegerField(default=1)
    current_attempt = models.ForeignKey("ReferenceGenerationAttempt", null=True, blank=True,
                                        on_delete=models.PROTECT, related_name="+")
    review = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["owner", "creation_key"],
                                               name="unique_reference_creation_key")]


class ReferenceGenerationAttempt(models.Model):
    class State(models.TextChoices):
        QUEUED = "queued"
        PROCESSING = "processing"
        SUCCEEDED = "succeeded"
        ERROR = "error"
        UNKNOWN = "unknown", "Outcome unknown"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    draft = models.ForeignKey(GoldenReferenceDraft, on_delete=models.PROTECT, related_name="attempts")
    sequence = models.PositiveIntegerField()
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    state = models.CharField(max_length=16, choices=State.choices, default=State.QUEUED, db_index=True)
    manifest = models.JSONField(default=dict)
    error_code = models.CharField(max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["sequence"]
        constraints = [
            models.UniqueConstraint(fields=["draft", "sequence"], name="unique_generation_sequence"),
            models.UniqueConstraint(fields=["draft"], condition=Q(state__in=["queued", "processing"]),
                                    name="one_inflight_reference_attempt"),
        ]


class ReferenceQuerySet(models.QuerySet):
    def update(self, **kwargs):
        if set(kwargs) - {"state"} and self.filter(state__in=["active", "retired"]).exists():
            raise ValueError("Submitted reference content is immutable.")
        if "state" in kwargs and kwargs["state"] not in {"active", "retired", "failed", "publishing"}:
            raise ValueError("Invalid reference state.")
        if kwargs.get("state") in {"failed", "publishing"} and self.filter(state__in=["active", "retired"]).exists():
            raise ValueError("Submitted reference state cannot be reset.")
        return super().update(**kwargs)

    def delete(self):
        raise ValueError("Historical references cannot be deleted.")


class GoldenReference(models.Model):
    class State(models.TextChoices):
        PUBLISHING = "publishing"
        ACTIVE = "active"
        RETIRED = "retired"
        FAILED = "failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="references")
    device = models.ForeignKey(ConfiguredDevice, on_delete=models.PROTECT, related_name="references")
    draft = models.ForeignKey(GoldenReferenceDraft, on_delete=models.PROTECT, related_name="publications")
    source_attempt = models.ForeignKey(ReferenceGenerationAttempt, on_delete=models.PROTECT, related_name="+")
    version = models.PositiveIntegerField()
    device_name = models.CharField(max_length=120)
    device_id_text = models.CharField(max_length=240, blank=True)
    upper_count = models.PositiveIntegerField(default=0)
    lower_count = models.PositiveIntegerField(default=0)
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    state = models.CharField(max_length=16, choices=State.choices, default=State.PUBLISHING, db_index=True)
    manifest = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    objects = ReferenceQuerySet.as_manager()

    class Meta:
        ordering = ["-submitted_at", "-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["device", "version"], name="unique_device_reference_version"),
            models.UniqueConstraint(fields=["device"], condition=Q(state="active"),
                                    name="one_active_device_reference"),
            models.UniqueConstraint(fields=["device"], condition=Q(state="publishing"),
                                    name="one_publishing_device_reference"),
            models.UniqueConstraint(fields=["draft"], condition=~Q(state="failed"),
                                    name="one_publication_per_draft"),
        ]

    def delete(self, *args, **kwargs):
        raise ValueError("Historical references cannot be deleted.")

    def save(self, *args, **kwargs):
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values_list("state", flat=True).first()
            if previous in {self.State.ACTIVE, self.State.RETIRED}:
                if set(kwargs.get("update_fields") or ()) != {"state"} or self.state not in {
                    self.State.ACTIVE, self.State.RETIRED,
                }:
                    raise ValueError("Submitted reference content is immutable.")
        return super().save(*args, **kwargs)


class ReferenceCorrection(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    draft = models.ForeignKey(GoldenReferenceDraft, on_delete=models.PROTECT, related_name="corrections")
    attempt = models.ForeignKey(ReferenceGenerationAttempt, on_delete=models.PROTECT, related_name="+")
    revision = models.PositiveIntegerField()
    observation_id = models.CharField(max_length=80)
    original = models.JSONField(null=True)
    corrected = models.JSONField(null=True)
    reason = models.CharField(max_length=500)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)


class ReferenceReviewRevision(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    draft = models.ForeignKey(GoldenReferenceDraft, on_delete=models.PROTECT, related_name="review_revisions")
    attempt = models.ForeignKey(ReferenceGenerationAttempt, on_delete=models.PROTECT, related_name="+")
    revision = models.PositiveIntegerField()
    content = models.JSONField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["draft", "revision"], name="unique_review_revision")]


class SetupAuditEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT,
                              related_name="+")
    action = models.CharField(max_length=60)
    resource_id = models.UUIDField(db_index=True)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
