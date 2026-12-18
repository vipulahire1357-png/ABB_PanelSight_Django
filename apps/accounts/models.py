import uuid

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils.crypto import salted_hmac


class Role(models.TextChoices):
    ADMIN = "ADMIN", "Admin"
    INSPECTOR = "INSPECTOR", "Inspector"


class User(AbstractUser):
    role = models.CharField(max_length=16, choices=Role.choices, blank=True, default="")
    auth_version = models.UUIDField(default=uuid.uuid4, editable=False)

    class Meta(AbstractUser.Meta):
        constraints = [
            models.CheckConstraint(
                condition=models.Q(role__in=["ADMIN", "INSPECTOR", ""]),
                name="accounts_valid_role",
            ),
        ]

    def _get_session_auth_hash(self, secret=None):
        # Django checks this on every authenticated request, including after reactivation.
        return salted_hmac(
            "panelsight.accounts.User.session",
            f"{self.password}:{self.auth_version}",
            secret=secret,
            algorithm="sha256",
        ).hexdigest()

    def save(self, *args, **kwargs):
        fields = kwargs.get("update_fields")
        security_fields = {"role", "is_active", "password"}
        if self.pk and not self._state.adding and (fields is None or security_fields.intersection(fields)):
            previous = type(self).objects.filter(pk=self.pk).values(
                *security_fields, "auth_version"
            ).first()
            changed = previous and any(
                getattr(self, field) != previous[field]
                for field in security_fields if fields is None or field in fields
            )
            if changed:
                self.auth_version = uuid.uuid4()
                if fields is not None:
                    kwargs["update_fields"] = set(fields) | {"auth_version"}
            elif previous:
                self.auth_version = previous["auth_version"]
        return super().save(*args, **kwargs)


class LoginThrottle(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    window_start = models.DateTimeField()
    failures = models.PositiveIntegerField(default=0)
    blocked_until = models.DateTimeField(null=True, blank=True)
