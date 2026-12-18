import hashlib
import io
import json
import tempfile
from datetime import timedelta
from pathlib import Path

import numpy as np
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.acquisitions.models import Acquisition
from common.image_acquisition.exceptions import IntegrityFailure
from common.image_acquisition.services import cleanup_expired, prepared_output, storage
from tests.image_helpers import encode, pattern

pytestmark = pytest.mark.django_db
RECT = {"x": 10, "y": 15, "width": 80, "height": 60}


@pytest.fixture
def private_media(settings):
    with tempfile.TemporaryDirectory(prefix="panelsight-media-") as directory:
        settings.MEDIA_ROOT = Path(directory)
        yield Path(directory)


def upload(client, purpose="inspection", data=None, filename="fake.txt"):
    return client.post(reverse("acquisition_upload", args=[purpose]), {
        "image": SimpleUploadedFile(filename, data if data is not None else encode(),
                                    content_type="application/octet-stream"),
        "method": "upload",
    })


def prepare(client, ident, rect=None):
    return client.post(reverse("acquisition_prepare", args=[ident]),
                       data=json.dumps({"crop": rect if rect is not None else RECT}),
                       content_type="application/json")


def test_upload_prepare_integrity_and_immutability(client, accounts, private_media):
    client.force_login(accounts["admin"])
    data = encode(pattern())
    response = upload(client, "setup", data)
    assert response.status_code == 201
    info = response.json()
    ident = info["acquisition_id"]
    assert info["source"]["source_sha256"] == hashlib.sha256(data).hexdigest()
    preview = client.get(info["preview_url"])
    assert preview.status_code == 200
    preview.close()
    response = prepare(client, ident)
    assert response.status_code == 200
    output = response.json()["output"]
    assert output["schema_version"] == "1.0"
    assert output["crop"] == RECT
    assert output["crop_dimensions"] == {"width": 80, "height": 60}
    typed = prepared_output(accounts["admin"], ident)
    assert typed.crop.width == 80
    assert typed.cropped_sha256 == output["cropped_sha256"]
    crop = client.get(response.json()["crop_url"])
    crop_bytes = b"".join(crop.streaming_content)
    crop.close()
    assert hashlib.sha256(crop_bytes).hexdigest() == output["cropped_sha256"]
    with Image.open(io.BytesIO(crop_bytes)) as roi:
        assert np.array_equal(np.asarray(roi), np.asarray(pattern())[15:75, 10:90])
    original = storage().checked_path(ident, "original", hashlib.sha256(data).hexdigest())
    assert original.read_bytes() == data
    with pytest.raises(FileExistsError):
        storage().write(ident, "original", lambda stream: stream.write(b"overwrite"))
    assert original.read_bytes() == data
    assert prepare(client, ident).json()["output"] == output
    assert prepare(client, ident, {**RECT, "x": 11}).status_code == 409
    original.write_bytes(b"tampered")
    with pytest.raises(IntegrityFailure):
        storage().checked_path(ident, "original", output["source"]["source_sha256"])


def test_permissions_and_cross_account_access(client, accounts, private_media):
    assert upload(client).status_code == 401
    client.force_login(accounts["inspector"])
    assert upload(client, "setup").status_code == 403
    assert client.get(reverse("setup")).status_code == 403
    assert client.get(reverse("inspection")).status_code == 200
    info = upload(client).json()
    ident = info["acquisition_id"]
    client.force_login(accounts["admin"])
    assert client.get(info["preview_url"]).status_code == 404
    assert prepare(client, ident).status_code == 404
    client.logout()
    assert client.get(info["preview_url"]).status_code == 401


def test_role_rechecked_on_each_access(client, accounts, private_media):
    from apps.accounts.services import change_role

    client.force_login(accounts["admin"])
    info = upload(client, "setup").json()
    # A revoked role invalidates sessions and prevents access to setup acquisitions.
    change_role("inspector", "ADMIN")
    change_role("admin", "INSPECTOR")
    assert client.get(info["preview_url"]).status_code == 401
    accounts["admin"].refresh_from_db()
    client.force_login(accounts["admin"])
    assert client.get(info["preview_url"]).status_code == 404


def test_invalid_upload_and_limits(client, accounts, private_media, settings):
    client.force_login(accounts["admin"])
    assert upload(client, data=b"not an image").status_code == 400
    assert upload(client, data=encode(fmt="BMP")).status_code == 400
    settings.IMAGE_MAX_BYTES = 100
    assert upload(client, data=encode()).status_code == 413
    assert not Acquisition.objects.exists()


def test_prepare_rejects_non_json(client, accounts, private_media):
    client.force_login(accounts["admin"])
    ident = upload(client).json()["acquisition_id"]
    response = client.post(reverse("acquisition_prepare", args=[ident]), {"crop": "invalid"})
    assert response.status_code == 400


def test_limits_are_scoped_to_authorized_upload(client, accounts, private_media, settings):
    settings.MAX_REQUEST_BYTES = 1024
    client.force_login(accounts["admin"])
    assert upload(client, data=encode()).status_code == 201
    response = client.generic("POST", reverse("login"), b"x", CONTENT_LENGTH="2048")
    assert response.status_code == 413
    client.logout()
    assert upload(client).status_code == 401


def test_csrf_and_shared_component(client, accounts, private_media):
    from apps.projects.services import create_project

    create_project(accounts["admin"], "Setup component test")
    client.force_login(accounts["admin"])
    response = client.get(reverse("setup"))
    assert b"data-image-acquisition" in response.content
    assert reverse("acquisition_upload", args=["setup"]).encode() in response.content
    for role in ("admin", "inspector"):
        client.force_login(accounts[role])
        assert b"Panel Information" in client.get(reverse("inspection")).content
    secure = Client(enforce_csrf_checks=True)
    secure.force_login(accounts["admin"])
    assert upload(secure).status_code == 403
    info = upload(client).json()
    assert prepare(secure, info["acquisition_id"]).status_code == 403


def test_expiry_and_cleanup(client, accounts, private_media):
    client.force_login(accounts["admin"])
    info = upload(client).json()
    ident = info["acquisition_id"]
    Acquisition.objects.filter(id=ident).update(expires_at=timezone.now() - timedelta(seconds=1))
    assert client.get(info["preview_url"]).status_code == 404
    assert prepare(client, ident).status_code == 404
    assert cleanup_expired() == 1
    assert not Acquisition.objects.filter(id=ident).exists()
    assert not storage().directory(ident).exists()
