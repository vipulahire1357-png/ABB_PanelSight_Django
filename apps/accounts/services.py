"""Account lifecycle operations used by the terminal commands."""
import logging

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import identify_hasher, is_password_usable
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F

from .models import Role

logger = logging.getLogger("panelsight.accounts")


class AccountError(Exception):
    pass


def _lock_accounts():
    # Obtain SQLite's writer lock before checking the last administrator.
    get_user_model().objects.filter(pk=-1).update(auth_version=F("auth_version"))


def _username(value):
    user_model = get_user_model()
    name = user_model.normalize_username(value.strip())
    try:
        user_model._meta.get_field("username").clean(name, None)
    except ValidationError as exc:
        raise AccountError("Enter a valid Django username.") from exc
    return name


def _role(value):
    role = value.strip().upper()
    if role not in Role.values:
        raise AccountError("Role must be ADMIN or INSPECTOR.")
    return role


def _password(password, user):
    try:
        validate_password(password, user)
    except ValidationError as exc:
        raise AccountError(" ".join(exc.messages)) from exc


def _get_user(username):
    try:
        return get_user_model().objects.get(username=_username(username))
    except get_user_model().DoesNotExist as exc:
        raise AccountError("Account not found.") from exc


def _usable_password(encoded):
    try:
        return is_password_usable(encoded) and bool(identify_hasher(encoded).decode(encoded))
    except (ValueError, TypeError, IndexError):
        return False


def _protect_last_admin(user):
    if not user.is_active or user.role != Role.ADMIN or not _usable_password(user.password):
        return
    others = get_user_model().objects.filter(is_active=True, role=Role.ADMIN).exclude(pk=user.pk)
    if not any(_usable_password(encoded) for encoded in others.values_list("password", flat=True)):
        raise AccountError("Keep at least one active administrator with a usable password.")


def create_account(username, role, password):
    user_model = get_user_model()
    username, role = _username(username), _role(role)
    user = user_model(username=username, role=role, is_staff=False, is_superuser=False)
    _password(password, user)
    user.set_password(password)
    try:
        with transaction.atomic():
            _lock_accounts()
            if any(name.casefold() == username.casefold()
                   for name in user_model.objects.values_list("username", flat=True)):
                raise AccountError("That username already exists.")
            user.save(force_insert=True)
    except IntegrityError as exc:
        raise AccountError("The account could not be created.") from exc
    logger.info("Account %s created with role %s", user.pk, role)
    return user


def change_role(username, role):
    role = _role(role)
    with transaction.atomic():
        _lock_accounts()
        user = _get_user(username)
        if role != Role.ADMIN:
            _protect_last_admin(user)
        user.role = role
        user.is_staff = user.is_superuser = False
        user.save(update_fields=["role", "is_staff", "is_superuser"])
    logger.info("Account %s role changed to %s", user.pk, role)


def set_active(username, active):
    with transaction.atomic():
        _lock_accounts()
        user = _get_user(username)
        if not active:
            _protect_last_admin(user)
        user.is_active = active
        user.save(update_fields=["is_active"])
    logger.info("Account %s active status changed to %s", user.pk, active)


def change_password(username, password):
    with transaction.atomic():
        _lock_accounts()
        user = _get_user(username)
        _password(password, user)
        user.set_password(password)
        user.save(update_fields=["password"])
    logger.info("Account %s password changed", user.pk)
