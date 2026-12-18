from django.conf import settings


def test_oversized_request_rejected_before_view(client):
    response = client.generic("POST", "/accounts/login/", b"x",
                              content_type="application/octet-stream",
                              CONTENT_LENGTH=str(settings.MAX_REQUEST_BYTES + 1))
    assert response.status_code == 413


def test_invalid_content_length_rejected(client):
    response = client.generic("POST", "/accounts/login/", b"x",
                              content_type="application/octet-stream", CONTENT_LENGTH="-1")
    assert response.status_code == 400
