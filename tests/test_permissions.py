from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.urls import reverse

from common.security.permissions import permitted, role_for

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("page", ["setup", "inspection", "results", "history"])
def test_anonymous_direct_access_redirects(client, page):
    response = client.get(reverse(page))
    assert response.status_code == 302
    assert reverse("login") in response.url


@pytest.mark.parametrize("role", ["admin", "inspector"])
def test_pages_and_navigation(client, accounts, role):
    client.force_login(accounts[role])
    expected = ["setup", "inspection", "results", "history"] if role == "admin" else [
        "inspection", "results"
    ]
    for page in ["setup", "inspection", "results", "history"]:
        response = client.get(reverse(page))
        if page not in expected:
            assert response.status_code == 403
            continue
        assert response.status_code == 200
        assert b"Panel workspace" in response.content
        assert [item["name"] for item in response.context["navigation_items"]] == expected
        for hidden in set(["setup", "inspection", "results", "history"]) - set(expected):
            assert f'href="{reverse(hidden)}"'.encode() not in response.content


@pytest.mark.parametrize("role", [None, "", "UNKNOWN", "admin"])
def test_invalid_roles_fail_closed(role):
    user = SimpleNamespace(is_authenticated=True, is_active=True, role=role)
    assert role_for(user) is None
    assert not permitted(user, "inspection")
    assert not permitted(user, "unknown")


def test_invalid_role_rejected_by_database(db):
    with pytest.raises(IntegrityError), transaction.atomic():
        get_user_model().objects.create(username="bad", role="UNKNOWN")


def test_unassigned_session_cannot_access_pages(client, db):
    user = get_user_model().objects.create_user(username="unassigned", password="unused")
    client.force_login(user)
    assert client.get(reverse("inspection")).status_code == 403
    assert client.get(reverse("home")).status_code == 403
