import unicodedata
import uuid

from django.conf import settings
from django.db import models


def name_key(value):
    return unicodedata.normalize("NFKC", " ".join(value.split())).casefold()


class Project(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    name_key = models.CharField(max_length=360, unique=True, editable=False)
    description = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                   related_name="created_projects")
    created_at = models.DateTimeField(auto_now_add=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    archived_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["name_key"]

    @property
    def active(self):
        return self.archived_at is None

    def save(self, *args, **kwargs):
        self.name = " ".join(self.name.split())
        self.name_key = name_key(self.name)
        if kwargs.get("update_fields") and "name" in kwargs["update_fields"]:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"name_key"}
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class ConfiguredDevice(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="devices")
    name = models.CharField(max_length=120)
    name_key = models.CharField(max_length=360, editable=False)
    description = models.TextField(blank=True)
    active = models.BooleanField(default=True, db_index=True)
    mandatory = models.BooleanField(default=True)
    reference_counter = models.PositiveIntegerField(default=0, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                   related_name="created_devices")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name_key"]
        constraints = [models.UniqueConstraint(fields=["project", "name_key"],
                                               name="unique_project_device_name")]

    def save(self, *args, **kwargs):
        self.name = " ".join(self.name.split())
        self.name_key = name_key(self.name)
        if kwargs.get("update_fields") and "name" in kwargs["update_fields"]:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"name_key"}
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.project} / {self.name}"
