from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from apps.accounts.services import (
    AccountError,
    change_password,
    change_role,
    create_account,
    set_active,
)
from backend import create_admin, manage_accounts
from tests.conftest import PASSWORD

pytestmark = pytest.mark.django_db


def test_secure_provisioning(db):
    user = create_account("operator", "inspector", PASSWORD)
    assert user.role == "INSPECTOR"
    assert user.check_password(PASSWORD)
    assert user.password != PASSWORD
    assert not user.is_staff and not user.is_superuser
    with pytest.raises(AccountError):
        create_account("OPERATOR", "ADMIN", PASSWORD)
    with pytest.raises(AccountError):
        create_account("other", "GATE", PASSWORD)
    with pytest.raises(AccountError):
        create_account("other", "ADMIN", "short")


def test_terminal_provisioning_and_review(db, capsys, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt: "operator" if "Username" in prompt else "INSPECTOR")
    with patch("getpass.getpass", return_value=PASSWORD):
        assert create_admin.main() == 0
    monkeypatch.setattr("sys.argv", ["manage_accounts", "review"])
    assert manage_accounts.main() == 0
    assert "operator | INSPECTOR | True" in capsys.readouterr().out


def test_password_confirmation_rejected(db, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt: "operator" if "Username" in prompt else "ADMIN")
    with patch("getpass.getpass", side_effect=[PASSWORD, "different"]):
        assert create_admin.main() == 1
    assert not get_user_model().objects.filter(username="operator").exists()


def test_last_active_admin_protected(accounts):
    with pytest.raises(AccountError, match="at least one"):
        set_active("admin", False)
    with pytest.raises(AccountError, match="at least one"):
        change_role("admin", "INSPECTOR")
    change_role("inspector", "ADMIN")
    set_active("admin", False)
    with pytest.raises(AccountError):
        change_role("inspector", "INSPECTOR")
    set_active("admin", True)
    change_role("inspector", "INSPECTOR")


def test_deactivation_invalidates_session_even_after_reactivation(client, accounts):
    client.force_login(accounts["inspector"])
    set_active("inspector", False)
    set_active("inspector", True)
    assert client.get(reverse("inspection")).status_code == 302


def test_role_change_invalidates_session(client, accounts):
    client.force_login(accounts["inspector"])
    change_role("inspector", "ADMIN")
    assert client.get(reverse("setup")).status_code == 302
    assert client.login(username="inspector", password=PASSWORD)
    assert client.get(reverse("setup")).status_code == 200


def test_password_change_invalidates_session(client, accounts):
    client.force_login(accounts["inspector"])
    change_password("inspector", "New violet copper 923!")
    assert client.get(reverse("inspection")).status_code == 302
    assert not client.login(username="inspector", password=PASSWORD)
    assert client.login(username="inspector", password="New violet copper 923!")
    with pytest.raises(AccountError):
        change_password("inspector", "short")


def test_disabled_account_cannot_login(client, accounts):
    set_active("inspector", False)
    assert not client.login(username="inspector", password=PASSWORD)
