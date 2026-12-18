import uuid

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from apps.references.models import SetupAuditEvent
from common.security.permissions import permitted

from .models import ConfiguredDevice, Project, name_key


def require_admin(user):
    if not user or not user.is_authenticated or not user.pk:
        raise PermissionDenied
    current = get_user_model().objects.filter(pk=user.pk, is_active=True).first()
    if not current or not permitted(current, "reference_management"):
        raise PermissionDenied
    return current


def writer_lock():
    # SQLite takes its write lock before lifecycle checks. Other databases use row locks too.
    Project.objects.filter(pk=uuid.UUID(int=0)).update(name_key=F("name_key"))


def audit(actor, action, resource_id, **details):
    SetupAuditEvent.objects.create(actor=actor, action=action, resource_id=resource_id, details=details)


def clean_name(value):
    if not isinstance(value, str):
        raise ValidationError("A name is required.")
    value = " ".join(value.split())
    if not value or len(value) > 120 or len(name_key(value)) > 360:
        raise ValidationError("Enter a name of up to 120 characters.")
    return value


def clean_description(value):
    if not isinstance(value, str) or len(value) > 2000:
        raise ValidationError("Description must be 2,000 characters or fewer.")
    return value.strip()


def active_projects():
    return Project.objects.filter(archived_at__isnull=True)


def historical_projects():
    return Project.objects.all()


def active_devices(project_id, *, mandatory_only=False):
    devices = ConfiguredDevice.objects.filter(project_id=project_id, project__archived_at__isnull=True, active=True)
    return devices.filter(mandatory=True) if mandatory_only else devices


def create_project(user, name, description=""):
    user = require_admin(user)
    name, description = clean_name(name), clean_description(description)
    try:
        with transaction.atomic():
            writer_lock()
            project = Project.objects.create(name=name, description=description, created_by=user)
            audit(user, "project.created", project.id)
            return project
    except IntegrityError:
        raise ValidationError("A project with this name already exists.") from None


def set_project_active(user, project_id, *, active):
    user = require_admin(user)
    with transaction.atomic():
        writer_lock()
        project = Project.objects.select_for_update().get(pk=project_id)
        if active:
            project.archived_at = project.archived_by = None
        elif project.active:
            project.archived_at, project.archived_by = timezone.now(), user
        project.save(update_fields=["archived_at", "archived_by"])
        audit(user, "project.reactivated" if active else "project.archived", project.id)
        return project


def create_device(user, project_id, name, description="", mandatory=True):
    user = require_admin(user)
    name, description = clean_name(name), clean_description(description)
    if not isinstance(mandatory, bool):
        raise ValidationError("Choose a valid mandatory status.")
    try:
        with transaction.atomic():
            writer_lock()
            project = active_projects().select_for_update().get(pk=project_id)
            device = ConfiguredDevice.objects.create(project=project, name=name, description=description,
                                                     mandatory=mandatory, created_by=user)
            audit(user, "device.created", device.id, project_id=str(project.id))
            return device
    except IntegrityError:
        raise ValidationError("A device with this name already exists in this project.") from None


def update_device(user, device_id, *, active, mandatory):
    user = require_admin(user)
    if not isinstance(active, bool) or not isinstance(mandatory, bool):
        raise ValidationError("Choose valid device settings.")
    with transaction.atomic():
        writer_lock()
        device = ConfiguredDevice.objects.select_for_update().select_related("project").get(pk=device_id)
        if active and not device.project.active:
            raise ValidationError("Reactivate the project first.")
        device.active, device.mandatory = active, mandatory
        device.save(update_fields=["active", "mandatory"])
        audit(user, "device.updated", device.id, active=active, mandatory=mandatory)
        return device
