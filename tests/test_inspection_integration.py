import asyncio
import hashlib
import io
import json
from datetime import timedelta
from pathlib import Path

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import transaction
from django.utils import timezone
from PIL import Image

from apps.acquisitions.models import Acquisition
from apps.inspections.engine_adapter import (
    build_engine_input,
    inspect_acquisition,
    inspect_acquisition_async,
)
from apps.inspections.management.commands.inspect_acquisition import mock_response
from common.image_acquisition.exceptions import (
    AcquisitionConflict,
    AcquisitionMissing,
    IntegrityFailure,
)
from common.image_acquisition.services import (
    create_acquisition,
    image_file,
    prepare_acquisition,
)
from inspection_engine import EngineConfig, InspectionEngine, PerceptionResult, ProcessingStatus
from inspection_engine.exceptions import InputValidationError
from inspection_engine.providers.fake import FakeProvider
from tests.image_helpers import encode

pytestmark = pytest.mark.django_db(transaction=True)
RECT = {"x": 10, "y": 10, "width": 120, "height": 75}


@pytest.fixture
def private_roots(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.EVIDENCE_ROOT = tmp_path / "evidence"
    settings.INFERENCE_PROVIDER = "abby"
    settings.ABBY_CONFIG = {"base_url": "https://api.abby.abb.com", "api_key": "", "model": "test"}
    settings.INSPECTION_ENGINE = {}
    return tmp_path


@pytest.fixture
def acquire(accounts, private_roots):
    def make(owner="admin", purpose="inspection", prepared=True):
        item = create_acquisition(accounts[owner], purpose, "upload", encode())
        if prepared:
            prepare_acquisition(accounts[owner], item.pk, RECT)
        return item.pk
    return make


@pytest.mark.parametrize(
    "owner,purpose,engine_purpose",
    [("admin", "setup", "golden_reference"), ("inspector", "inspection", "inspection"),
     ("admin", "inspection", "inspection")],
)
def test_prepared_acquisition_to_serialized_perception(
    accounts, acquire, owner, purpose, engine_purpose,
):
    ident = acquire(owner, purpose)
    original = image_file(accounts[owner], ident, "original")
    crop = image_file(accounts[owner], ident, "crop")
    before = original.read_bytes(), crop.read_bytes()
    provider = FakeProvider(mock_response)
    engine = InspectionEngine(EngineConfig(), provider=provider)
    artifacts = inspect_acquisition(accounts[owner], ident, purpose=engine_purpose, engine=engine)
    result = artifacts.result
    assert result.status == ProcessingStatus.COMPLETE
    assert result.acquisition_id == str(ident)
    assert result.cropped_sha256 == hashlib.sha256(before[1]).hexdigest()
    assert result.device.device_id.text == "MOCK-ID"
    assert len(result.ferrules.upper) == len(result.ferrules.lower) == 1
    assert result.to_source_box(result.device.bbox)[0] == result.device.bbox[0] + RECT["x"]
    assert PerceptionResult.model_validate_json(result.model_dump_json()) == result
    with Image.open(io.BytesIO(artifacts.annotated_png)) as annotation:
        assert annotation.size == (RECT["width"], RECT["height"])
    assert artifacts.annotated_png != before[1]
    assert (original.read_bytes(), crop.read_bytes()) == before
    assert len(provider.requests) == 1


def test_unauthorized_cross_account_and_wrong_purpose(accounts, acquire):
    ident = acquire("admin", "setup")
    for user, purpose in ((AnonymousUser(), "golden_reference"),
                          (accounts["inspector"], "golden_reference"),
                          (accounts["admin"], "inspection"),
                          (accounts["admin"], "evaluation")):
        with pytest.raises(AcquisitionMissing):
            build_engine_input(user, ident, purpose=purpose)
    with pytest.raises(AcquisitionMissing):
        build_engine_input(accounts["admin"], "invalid-id", purpose="golden_reference")
    with pytest.raises(ValueError):
        from inspection_engine import InferenceOptions
        build_engine_input(accounts["admin"], ident, purpose="golden_reference",
                           options=InferenceOptions(purpose="inspection"))


def test_revoked_role_is_rechecked_from_database(accounts, acquire):
    ident = acquire("admin", "setup")
    type(accounts["admin"]).objects.filter(pk=accounts["admin"].pk).update(role="INSPECTOR")
    with pytest.raises(AcquisitionMissing):
        build_engine_input(accounts["admin"], ident, purpose="golden_reference")


def test_expired_and_unprepared_are_rejected(accounts, acquire):
    ident = acquire(prepared=False)
    with pytest.raises(AcquisitionConflict):
        build_engine_input(accounts["admin"], ident, purpose="inspection")
    Acquisition.objects.filter(pk=ident).update(expires_at=timezone.now() - timedelta(seconds=1))
    with pytest.raises(AcquisitionMissing):
        build_engine_input(accounts["admin"], ident, purpose="inspection")


def test_crop_tampering_and_cleanup_race(accounts, acquire, monkeypatch):
    ident = acquire()
    path = image_file(accounts["admin"], ident, "crop")
    original = image_file(accounts["admin"], ident, "original").read_bytes()
    saved = path.read_bytes()
    path.write_bytes(b"tampered")
    with pytest.raises(IntegrityFailure):
        build_engine_input(accounts["admin"], ident, purpose="inspection")
    assert image_file(accounts["admin"], ident, "original").read_bytes() == original
    path.write_bytes(saved)
    monkeypatch.setattr("apps.inspections.engine_adapter.image_file",
                        lambda *args: path.with_name("removed.png"))
    with pytest.raises(IntegrityFailure, match="unavailable"):
        build_engine_input(accounts["admin"], ident, purpose="inspection")


def test_exact_bytes_rechecked_after_path_verification(accounts, acquire, monkeypatch, tmp_path):
    ident = acquire()
    replacement = tmp_path / "replacement.png"
    replacement.write_bytes(encode())
    monkeypatch.setattr("apps.inspections.engine_adapter.image_file", lambda *args: replacement)
    with pytest.raises(IntegrityFailure, match="integrity"):
        build_engine_input(accounts["admin"], ident, purpose="inspection")


def test_invalid_dimensions_and_schema_rejected(accounts, acquire):
    ident = acquire()
    item = Acquisition.objects.get(pk=ident)
    data = item.output
    data["crop"]["width"] -= 1
    data["crop_dimensions"]["width"] -= 1
    Acquisition.objects.filter(pk=ident).update(output=data)
    with pytest.raises(InputValidationError) as exc:
        build_engine_input(accounts["admin"], ident, purpose="inspection")
    assert exc.value.code == "image_dimensions_mismatch"
    data["schema_version"] = "9.0"
    Acquisition.objects.filter(pk=ident).update(output=data)
    with pytest.raises(InputValidationError) as exc:
        build_engine_input(accounts["admin"], ident, purpose="inspection")
    assert exc.value.code == "acquisition_schema_unsupported"


def test_inference_rejected_inside_transaction(accounts, acquire):
    ident = acquire()
    with transaction.atomic(), pytest.raises(RuntimeError, match="transaction"):
        inspect_acquisition(accounts["admin"], ident, purpose="inspection")


def test_shared_async_engine_and_no_database_transaction(accounts, acquire):
    ident = acquire()
    provider = FakeProvider(mock_response)

    async def run():
        async with InspectionEngine(EngineConfig(), provider=provider) as engine:
            return await inspect_acquisition_async(accounts["admin"], ident, purpose="inspection", engine=engine)

    artifacts = asyncio.run(run())
    assert artifacts.result.status == ProcessingStatus.COMPLETE
    assert len(provider.requests) == 1


def test_provider_error_and_malformed_response(accounts, acquire):
    from inspection_engine.exceptions import ProviderAuthError

    ident = acquire()
    for response, code in ((ProviderAuthError("denied"), "provider_auth"),
                           ("{broken", "response_invalid_json")):
        provider = FakeProvider(lambda _request, response=response: response)
        artifacts = inspect_acquisition(
            accounts["admin"], ident, purpose="inspection",
            engine=InspectionEngine(EngineConfig(), provider=provider),
        )
        assert artifacts.result.status == ProcessingStatus.ERROR
        assert artifacts.result.error.code == code
        assert len(provider.requests) == 1


def test_command_private_artifacts_and_owner_scoped_cleanup(accounts, acquire, settings):
    ident = acquire("inspector")
    output = io.StringIO()
    call_command("inspect_acquisition", owner="inspector", acquisition=ident, purpose="inspection",
                 stdout=output)
    root = Path(settings.EVIDENCE_ROOT) / "engine-tests"
    directories = list(root.iterdir())
    assert len(directories) == 1
    run = directories[0]
    assert {p.name for p in run.iterdir()} == {
        "manifest.json", "result.json", "annotation.png", "metrics.json", "issues.json",
    }
    manifest = json.loads((run / "manifest.json").read_text())
    result = PerceptionResult.model_validate_json((run / "result.json").read_text())
    assert manifest["mode"] == "mock" and manifest["owner_id"] == str(accounts["inspector"].pk)
    assert result.provenance.provider == "fake" and "mock" in output.getvalue()
    assert not run.is_relative_to(Path(settings.MEDIA_ROOT))
    with pytest.raises(CommandError):
        call_command("inspect_acquisition", owner="admin", cleanup=run.name)
    assert run.exists()
    call_command("inspect_acquisition", owner="inspector", cleanup=run.name)
    assert not run.exists()


def test_command_live_requires_both_flags_and_credentials(accounts, acquire, settings, monkeypatch):
    ident = acquire()
    settings.ABBY_CONFIG = {"base_url": "https://api.abby.abb.com", "api_key": "", "model": "test"}
    def forbidden(*args, **kwargs):
        pytest.fail("No live provider should be started")
    monkeypatch.setattr("inspection_engine.providers.abby.AbbyProvider.start", forbidden)
    for flags in ({"live": True}, {"authorize_paid_requests": True},
                  {"live": True, "authorize_paid_requests": True}):
        with pytest.raises(CommandError):
            call_command("inspect_acquisition", owner="admin", acquisition=ident,
                         purpose="inspection", **flags)
    assert not (Path(settings.EVIDENCE_ROOT) / "engine-tests").exists()


def test_command_rejects_wrong_owner_and_purpose(accounts, acquire):
    ident = acquire("admin", "setup")
    for owner, purpose in (("inspector", "golden_reference"), ("admin", "inspection")):
        with pytest.raises(CommandError):
            call_command("inspect_acquisition", owner=owner, acquisition=ident, purpose=purpose)
