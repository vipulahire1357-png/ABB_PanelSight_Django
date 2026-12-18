from unittest.mock import patch

import pytest
from django.db import DatabaseError
from django.urls import reverse


@pytest.mark.django_db
def test_health_endpoints(client):
    assert client.get(reverse("health_live")).json() == {"status": "alive"}
    response = client.get(reverse("health_ready"))
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}
    assert client.post(reverse("health_live")).status_code == 405


def test_readiness_failure_is_sanitized(client):
    with patch("apps.core.views.connection.cursor", side_effect=DatabaseError("private path")):
        response = client.get(reverse("health_ready"))
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}
    assert b"private" not in response.content
