from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import LoginThrottle
from apps.accounts.throttling import keys_for
from tests.conftest import PASSWORD

pytestmark = pytest.mark.django_db


def sign_in(client, username="admin", password=PASSWORD, **extra):
    return client.post(reverse("login"), {"username": username, "password": password, **extra})


def test_login_logout_and_session_rotation(client, accounts):
    session = client.session
    session["prelogin"] = True
    session.save()
    old_key = session.session_key
    assert sign_in(client).status_code == 302
    assert client.session.session_key != old_key
    assert client.session["prelogin"] is True
    assert client.get(reverse("home")).url == reverse("setup")
    assert client.get(reverse("logout")).status_code == 405
    assert client.post(reverse("logout")).status_code == 302
    assert client.get(reverse("inspection")).status_code == 302


def test_invalid_login_and_redirect_safety(client, accounts):
    response = sign_in(client, password="wrong")
    assert response.status_code == 200
    assert b"username or password is incorrect" in response.content
    response = sign_in(client, next="https://attacker.example/")
    assert response.url == reverse("home")


def test_throttle_and_expiry(client, accounts):
    for _ in range(5):
        assert sign_in(client, password="wrong").status_code == 200
    response = sign_in(client)
    assert response.status_code == 429
    assert int(response["Retry-After"]) > 0
    LoginThrottle.objects.update(blocked_until=timezone.now() - timedelta(seconds=1))
    assert sign_in(client).status_code == 302
    assert not LoginThrottle.objects.filter(blocked_until__gt=timezone.now()).exists()


def test_source_throttle_covers_multiple_accounts(client):
    for i in range(20):
        assert sign_in(client, username=f"missing{i}", password="wrong").status_code == 200
    assert sign_in(client, username="another", password="wrong").status_code == 429


def test_throttle_keys_are_pseudonymous():
    request = RequestFactory().post("/accounts/login/", {"username": "private-user"},
                                    REMOTE_ADDR="192.0.2.10")
    keys = keys_for(request)
    assert len(set(keys)) == 2
    assert all(len(key) == 64 and "private" not in key and "192.0.2" not in key for key in keys)


def test_missing_role_cannot_sign_in(client):
    get_user_model().objects.create_user(username="unassigned", password=PASSWORD)
    assert sign_in(client, username="unassigned").status_code == 200
    assert client.get(reverse("inspection")).status_code == 302


def test_csrf_on_login_and_logout(accounts):
    client = Client(enforce_csrf_checks=True)
    assert sign_in(client).status_code == 403
    client.get(reverse("login"))
    token = client.cookies["csrftoken"].value
    response = client.post(reverse("login"), {"username": "admin", "password": PASSWORD,
                                              "csrfmiddlewaretoken": token})
    assert response.status_code == 302
    assert client.cookies["csrftoken"].value != token
    assert client.post(reverse("logout")).status_code == 403
    assert client.post(reverse("logout"), {
        "csrfmiddlewaretoken": client.cookies["csrftoken"].value
    }).status_code == 302


def test_private_responses_are_not_cached(client, accounts):
    sign_in(client)
    response = client.get(reverse("inspection"))
    assert "no-store" in response["Cache-Control"]
    assert response["X-Frame-Options"] == "DENY"
    assert response["X-Content-Type-Options"] == "nosniff"
