import asyncio
import copy
import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import httpx
import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, OperationalError, close_old_connections
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.acquisitions.models import Acquisition
from apps.inspections.management.commands.inspect_acquisition import mock_response
from apps.projects.models import ConfiguredDevice, Project
from apps.projects.services import create_device, create_project, set_project_active, update_device
from apps.references.evidence import EvidenceError, bundle_path, read_bundle
from apps.references.generation import (
    Conflict,
    claim_attempt,
    create_draft,
    load_result,
    owned_draft,
    queue_generation,
    recover_processing,
    save_review,
)
from apps.references.models import GoldenReference as Reference
from apps.references.models import GoldenReferenceDraft as Draft
from apps.references.models import ReferenceGenerationAttempt as Attempt
from apps.references.models import SetupAuditEvent
from apps.references.publication import (
    active_reference,
    approve_review,
    clone_reference,
    set_reference_active,
    submit_reference,
    verified_reference,
)
from apps.references.recovery import recover_promotions, recover_publications
from apps.references.review import parse_review, required_resolutions
from apps.references.worker import WorkerBusy, process_one, worker_lock
from common.image_acquisition.exceptions import AcquisitionError
from common.image_acquisition.services import (
    cleanup_expired,
    create_acquisition,
    image_file,
    prepare_acquisition,
)
from inspection_engine import EngineConfig, InspectionEngine
from inspection_engine.config import AbbyConfig
from inspection_engine.providers.abby import AbbyProvider
from inspection_engine.providers.fake import FakeProvider
from tests.image_helpers import encode, pattern

pytestmark = pytest.mark.django_db(transaction=True)
RECT = {"x": 10, "y": 10, "width": 300, "height": 220}


@pytest.fixture
def private(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.EVIDENCE_ROOT = tmp_path / "evidence"
    settings.REFERENCE_LIVE_ENABLED = True
    settings.INFERENCE_PROVIDER = "abby"
    settings.ABBY_CONFIG = {"base_url": "https://api.abby.abb.com", "api_key": "unit-test-only", "model": "test"}
    settings.INSPECTION_ENGINE = {}
    return tmp_path


@pytest.fixture
def setup_data(accounts, private):
    admin = accounts["admin"]
    project = create_project(admin, "INLVS", "Low-voltage switchgear")
    device = create_device(admin, project.id, "VMR-1")
    acquisition = create_acquisition(admin, "setup", "upload", encode(pattern(340, 250)))
    prepare_acquisition(admin, acquisition.id, RECT)
    return admin, project, device, acquisition


def draft_for(data, key=None):
    admin, project, device, acquisition = data
    return create_draft(admin, project_id=project.id, device_id=device.id, acquisition_id=acquisition.id,
                        description="Reference", creation_key=key or uuid.uuid4())[0]


def run_mock_gateway(draft, *, response=None, fake=False):
    # Exercise the real ABBY client with an in-process HTTP transport. No network is used.
    config = EngineConfig(abby=AbbyConfig(api_key="unit-test-only"))
    calls = []

    def transport(request):
        calls.append(request)
        body = response if response is not None else mock_response(None)
        if isinstance(body, BaseException):
            raise body
        if isinstance(body, httpx.Response):
            return body
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(body)},
                                                       "finish_reason": "stop"}], "model": "test-model"})

    provider = (FakeProvider(lambda _: mock_response(None)) if fake else
                AbbyProvider(config.abby, transport=httpx.MockTransport(transport)))

    async def run():
        async with InspectionEngine(config, provider=provider) as engine:
            assert await process_one(engine)

    asyncio.run(run())
    draft.refresh_from_db()
    return calls


def reviewed(draft):
    result, _ = load_result(draft)
    data = copy.deepcopy(draft.review)
    data["device_count"] = 1
    data["rows"] = {row: "present" if any(f["row"] == row for f in data["ferrules"]) else "empty"
                    for row in ("upper", "lower")}
    data["resolutions"] = {key: "Verified against the physical device." for key in required_resolutions(result)}
    return data


def ready(data):
    draft = draft_for(data)
    queue_generation(data[0], draft.id, draft.revision)
    calls = run_mock_gateway(draft)
    assert len(calls) == 1 and draft.state == Draft.State.REVIEW
    draft = save_review(data[0], draft.id, draft.revision, reviewed(draft), "Physical device checked")
    return approve_review(data[0], draft.id, draft.revision, confirmed=True)


def test_project_device_lifecycle(accounts, private):
    admin = accounts["admin"]
    p = create_project(admin, "  INLVS  ")
    with pytest.raises(ValidationError):
        create_project(admin, "inlvs")
    with pytest.raises(ValidationError):
        create_project(admin, "  ")
    p2 = create_project(admin, "Other")
    d = create_device(admin, p.id, "  VMR-1  ", mandatory=False)
    with pytest.raises(ValidationError):
        create_device(admin, p.id, "vmr-1")
    assert create_device(admin, p2.id, "vmr-1").project_id == p2.id
    update_device(admin, d.id, active=False, mandatory=True)
    d.refresh_from_db()
    assert not d.active and d.mandatory
    set_project_active(admin, p.id, active=False)
    with pytest.raises(Project.DoesNotExist):
        create_device(admin, p.id, "Fuse")
    with pytest.raises(ValidationError):
        update_device(admin, d.id, active=True, mandatory=True)
    set_project_active(admin, p.id, active=True)
    assert Project.objects.get(pk=p.id).active
    with pytest.raises(PermissionDenied):
        create_project(accounts["inspector"], "Forbidden")


def test_setup_promotion_is_independent_of_expiry_and_immutable(setup_data):
    admin, _, _, acquisition = setup_data
    original = image_file(admin, acquisition.id, "original").read_bytes()
    draft = draft_for(setup_data)
    files = read_bundle("drafts", draft.id, draft.base_manifest)
    assert files["original.bin"] == original
    Acquisition.objects.filter(pk=acquisition.id).update(expires_at=timezone.now() - timedelta(seconds=1))
    assert cleanup_expired() == 1
    queue_generation(admin, draft.id, draft.revision)
    assert len(run_mock_gateway(draft)) == 1
    assert draft.state == Draft.State.REVIEW
    assert read_bundle("drafts", draft.id, draft.base_manifest)["original.bin"] == original


def test_wrong_purpose_owner_expiry_and_tampering(setup_data, accounts):
    admin, project, device, acquisition = setup_data
    other = create_acquisition(admin, "inspection", "upload", encode(pattern(340, 250)))
    prepare_acquisition(admin, other.id, RECT)
    args = dict(project_id=project.id, device_id=device.id, description="", creation_key=uuid.uuid4())
    with pytest.raises(AcquisitionError):
        create_draft(admin, acquisition_id=other.id, **args)
    with pytest.raises(PermissionDenied):
        create_draft(accounts["inspector"], acquisition_id=acquisition.id, **args)
    path = image_file(admin, acquisition.id, "normalized")
    path.write_bytes(b"tampered")
    with pytest.raises(AcquisitionError):
        create_draft(admin, acquisition_id=acquisition.id, **args)
    Acquisition.objects.filter(pk=other.id).update(expires_at=timezone.now() - timedelta(seconds=1))
    with pytest.raises(AcquisitionError):
        create_draft(admin, acquisition_id=other.id, **args)


def test_idempotent_generation_and_unknown_requires_reconciliation(setup_data, settings):
    admin, project, device, acq = setup_data
    key = uuid.uuid4()
    draft = draft_for(setup_data, key)
    assert draft_for(setup_data, key).id == draft.id
    with pytest.raises(Conflict):
        create_draft(admin, project_id=project.id, device_id=device.id, acquisition_id=acq.id,
                     description="Different", creation_key=key)
    attempt = queue_generation(admin, draft.id, draft.revision)
    with pytest.raises(Conflict):
        queue_generation(admin, draft.id, draft.revision)
    assert claim_attempt() == attempt.id
    recover_processing()
    draft.refresh_from_db()
    attempt.refresh_from_db()
    assert draft.state == Draft.State.UNKNOWN and attempt.state == Attempt.State.UNKNOWN
    with pytest.raises(Conflict):
        queue_generation(admin, draft.id, draft.revision)
    queue_generation(admin, draft.id, draft.revision, acknowledge_unknown=True,
                     reconciliation_note="Gateway owner confirmed outcome.")
    assert draft.attempts.count() == 2
    settings.REFERENCE_LIVE_ENABLED = False
    draft.refresh_from_db()
    with pytest.raises(ValidationError):
        queue_generation(admin, draft.id, draft.revision)


def test_fake_provider_cannot_become_reference(setup_data):
    draft = draft_for(setup_data)
    queue_generation(setup_data[0], draft.id, draft.revision)
    run_mock_gateway(draft, fake=True)
    assert draft.state == Draft.State.ERROR and not draft.current_attempt_id
    assert draft.attempts.get().error_code == "untrusted_provider"
    with pytest.raises(Conflict):
        submit_reference(setup_data[0], draft.id, draft.revision, confirmed=True)


def test_review_corrections_validation_and_immutable_original(setup_data):
    admin = setup_data[0]
    draft = draft_for(setup_data)
    queue_generation(admin, draft.id, draft.revision)
    run_mock_gateway(draft)
    result, files = load_result(draft)
    original = files["perception.json"]
    data = reviewed(draft)
    data["device_id"]["text"] = "ID-CORRECTED"
    data["ferrules"][0]["text"] = "F-CORRECTED"
    data["ferrules"][0]["bbox"][0] += 1
    data["ferrules"][0]["row"] = "lower"
    data["ferrules"].pop()
    data["ferrules"].append({"id": "m-" + str(uuid.uuid4()), "text": "F-NEW", "row": "upper",
                            "bbox": [10, 10, 25, 25]})
    old_revision = draft.revision
    draft = save_review(admin, draft.id, old_revision, data, "Corrected labels and row")
    assert draft.corrections.count() >= 4
    assert draft.review_revisions.count() == 1
    assert load_result(draft)[1]["perception.json"] == original
    with pytest.raises(Conflict):
        save_review(admin, draft.id, old_revision, data, "Stale change")
    invalid = copy.deepcopy(data)
    invalid["device_bbox"] = [0, 0, 10000, 10]
    with pytest.raises(ValueError):
        save_review(admin, draft.id, draft.revision, invalid, "Invalid box")
    with pytest.raises(ValueError):
        parse_review(draft.review, result, final=True)
    assert bundle_path("attempts", draft.current_attempt_id).exists()


def test_empty_rows_require_explicit_confirmation(setup_data):
    draft = draft_for(setup_data)
    queue_generation(setup_data[0], draft.id, draft.revision)
    run_mock_gateway(draft)
    result, _ = load_result(draft)
    data = reviewed(draft)
    data["ferrules"] = [f for f in data["ferrules"] if f["row"] == "upper"]
    data["rows"]["lower"] = "unresolved"
    with pytest.raises(ValueError, match="row"):
        parse_review(data, result, final=True)
    data["rows"]["lower"] = "empty"
    assert parse_review(data, result, final=True)["rows"]["lower"] == "empty"


def test_submit_version_lifecycle_and_private_integrity(setup_data):
    admin, project, device, _ = setup_data
    draft = ready(setup_data)
    with pytest.raises(ValidationError):
        submit_reference(admin, draft.id, draft.revision, confirmed=False)
    reference = submit_reference(admin, draft.id, draft.revision, confirmed=True)
    contract, files = verified_reference(reference)
    assert contract["schema_version"] == "panelsight.golden_reference.v1"
    assert contract["device_name"] == "VMR-1" and reference.version == 1
    assert active_reference(project.id, device.id)[0].id == reference.id
    clone = clone_reference(admin, reference.id, uuid.uuid4())
    assert clone.state == Draft.State.REVIEW and clone.current_attempt_id == draft.current_attempt_id
    clone = approve_review(admin, clone.id, clone.revision, confirmed=True)
    second = submit_reference(admin, clone.id, clone.revision, confirmed=True)
    reference.refresh_from_db()
    assert reference.state == Reference.State.RETIRED and second.version == 2
    set_reference_active(admin, reference.id, active=True)
    second.refresh_from_db()
    assert second.state == Reference.State.RETIRED
    set_reference_active(admin, reference.id, active=False)
    with pytest.raises(Reference.DoesNotExist):
        active_reference(project.id, device.id)
    set_project_active(admin, project.id, active=False)
    with pytest.raises(ValidationError):
        set_reference_active(admin, second.id, active=True)
    assert verified_reference(reference)[1]["original.bin"] == files["original.bin"]
    path = bundle_path("references", second.id) / "crop.png"
    path.write_bytes(b"tampered")
    with pytest.raises(EvidenceError):
        verified_reference(second)
    assert SetupAuditEvent.objects.filter(action="reference.submitted").count() == 2


def test_submission_rejects_tampered_evidence_and_preserves_previous(setup_data):
    admin, _, _, _ = setup_data
    first = ready(setup_data)
    reference = submit_reference(admin, first.id, first.revision, confirmed=True)
    second = clone_reference(admin, reference.id, uuid.uuid4())
    second = approve_review(admin, second.id, second.revision, confirmed=True)
    (bundle_path("drafts", second.id) / "crop.png").write_bytes(b"tampered")
    with pytest.raises(EvidenceError):
        submit_reference(admin, second.id, second.revision, confirmed=True)
    reference.refresh_from_db()
    assert reference.state == Reference.State.ACTIVE
    assert Reference.objects.filter(device=reference.device, state=Reference.State.ACTIVE).count() == 1


def test_publication_filesystem_failure_and_recovery(setup_data, monkeypatch):
    admin = setup_data[0]
    draft = ready(setup_data)
    def fail(*args):
        raise EvidenceError("storage unavailable")
    monkeypatch.setattr("apps.references.publication.write_bundle", fail)
    with pytest.raises(EvidenceError):
        submit_reference(admin, draft.id, draft.revision, confirmed=True)
    draft.refresh_from_db()
    assert draft.state == Draft.State.READY
    assert Reference.objects.get(draft=draft).state == Reference.State.FAILED


def test_promotion_reconciliation(setup_data, monkeypatch):
    def fail(*args):
        raise EvidenceError("storage unavailable")
    monkeypatch.setattr("apps.references.generation.write_bundle", fail)
    with pytest.raises(EvidenceError):
        draft_for(setup_data)
    draft = Draft.objects.get()
    assert draft.state == Draft.State.PROMOTING
    assert recover_promotions()
    recover_promotions(apply=True)
    draft.refresh_from_db()
    assert draft.state == Draft.State.DISCARDED
    assert recover_publications() == []


def test_concurrent_submission_and_database_constraints(setup_data):
    admin, _, device, _ = setup_data
    draft = ready(setup_data)
    def submit():
        close_old_connections()
        try:
            return submit_reference(admin, draft.id, draft.revision, confirmed=True).id
        except (Conflict, IntegrityError, OperationalError):
            return None
        finally:
            close_old_connections()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: submit(), range(2)))
    assert sum(item is not None for item in results) == 1
    assert Reference.objects.filter(device=device, state=Reference.State.ACTIVE).count() == 1
    ref = Reference.objects.get(device=device)
    with pytest.raises(IntegrityError):
        Reference.objects.create(project=ref.project, device=device, draft=ref.draft,
                                 source_attempt=ref.source_attempt, version=99, device_name="VMR-1",
                                 submitted_by=admin, state=Reference.State.ACTIVE)


def test_worker_lock_and_resource_authorization(setup_data, accounts):
    draft = draft_for(setup_data)
    with worker_lock():
        with pytest.raises(WorkerBusy), worker_lock():
            pass
    with pytest.raises(PermissionDenied):
        owned_draft(accounts["inspector"], draft.id)
    type(setup_data[0]).objects.filter(pk=setup_data[0].pk).update(role="INSPECTOR")
    with pytest.raises(PermissionDenied):
        owned_draft(setup_data[0], draft.id)


def test_http_admin_workflow_and_refresh(accounts, private, client):
    admin = accounts["admin"]
    client.force_login(admin)
    assert client.get(reverse("setup")).status_code == 200
    response = client.post(reverse("project_create"), {"name": "INLVS", "description": "Switchgear"})
    assert response.status_code == 302
    project = Project.objects.get()
    client.post(reverse("device_create"), {"project": project.id, "name": "VMR-1", "mandatory": "on"})
    device = ConfiguredDevice.objects.get()
    acquisition = create_acquisition(admin, "setup", "upload", encode(pattern(340, 250)))
    prepare_acquisition(admin, acquisition.id, RECT)
    payload = {"project": project.id, "device": device.id, "acquisition": acquisition.id,
               "creation_key": uuid.uuid4(), "description": "Verified device"}
    response = client.post(reverse("reference_generate"), payload)
    assert response.status_code == 302
    draft = Draft.objects.get()
    assert draft.state == Draft.State.QUEUED
    assert client.post(reverse("reference_generate"), payload).status_code == 302
    for _ in range(3):
        assert client.get(response.url).status_code == 200
        assert client.get(reverse("draft_status", args=[draft.id])).json()["state"] == "queued"
    assert draft.attempts.count() == 1
    assert len(run_mock_gateway(draft)) == 1
    assert client.get(response.url).status_code == 200
    data = reviewed(draft)
    saved = client.post(reverse("review_save", args=[draft.id]),
                        data=json.dumps({"revision": draft.revision, "review": data, "reason": "Checked device"}),
                        content_type="application/json")
    assert saved.status_code == 200
    assert client.post(reverse("review_save", args=[draft.id]),
                       data=json.dumps({"revision": draft.revision, "review": data, "reason": "Stale edit"}),
                       content_type="application/json").status_code == 409
    draft.refresh_from_db()
    action = reverse("draft_action", args=[draft.id])
    assert client.post(action, {"revision": draft.revision, "operation": "approve", "confirm": "yes"}).status_code == 302
    draft.refresh_from_db()
    response = client.post(action, {"revision": draft.revision, "operation": "submit", "confirm": "yes"})
    reference = Reference.objects.get()
    assert response.url == reverse("reference_detail", args=[reference.id])
    assert client.get(response.url).status_code == 200
    image = client.get(reverse("reference_image", args=[reference.id, "review"]))
    assert image.status_code == 200 and image["Content-Type"] == "image/png"
    assert "no-store" in image["Cache-Control"]
    assert client.get(reverse("setup")).status_code == 200
    assert client.get(reverse("inspection")).status_code == 200
    assert draft.attempts.count() == 1


def test_setup_explains_live_generation_gate(setup_data, settings, client):
    admin, _, _, _ = setup_data
    client.force_login(admin)
    settings.REFERENCE_LIVE_ENABLED = False
    page = client.get(reverse("setup")).content.decode()
    assert "PANELSIGHT_REFERENCE_LIVE_ENABLED=auto" in page
    assert 'data-enabled="0"' in page

    settings.REFERENCE_LIVE_ENABLED = True
    settings.ABBY_CONFIG = {"base_url": "https://api.abby.abb.com", "api_key": "", "model": "test"}
    page = client.get(reverse("setup")).content.decode()
    assert "PANELSIGHT_ABBY_API_KEY" in page
    assert 'data-enabled="0"' in page

    settings.ABBY_CONFIG = {"base_url": "https://api.abby.abb.com", "api_key": "unit-test-only", "model": "test"}
    page = client.get(reverse("setup")).content.decode()
    assert 'data-enabled="1"' in page
    assert "unit-test-only" not in page


def test_local_server_worker_processes_explicit_generation(setup_data, settings, monkeypatch):
    from apps.inspections import local_worker, worker

    settings.LOCAL_INFERENCE_AUTOSTART = True
    original = worker.run_unified
    calls = []

    def transport(request):
        calls.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(mock_response(None))},
                                                     "finish_reason": "stop"}], "model": "test"})

    def factory(config):
        return InspectionEngine(config, provider=AbbyProvider(config.abby, transport=httpx.MockTransport(transport)))

    async def run_mocked(config, **kwargs):
        await original(config, **kwargs, engine_factory=factory)

    monkeypatch.setattr(worker, "run_unified", run_mocked)
    draft = draft_for(setup_data)
    local_worker.enable_local_worker()
    try:
        assert not calls
        queue_generation(setup_data[0], draft.id, draft.revision)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                draft.refresh_from_db()
            except OperationalError:
                time.sleep(0.05)
                continue
            if draft.state not in {Draft.State.QUEUED, Draft.State.PROCESSING}:
                break
            time.sleep(0.05)
        assert draft.state == Draft.State.REVIEW
        assert len(calls) == 1
    finally:
        local_worker.stop_local_worker()


def test_resume_preserves_queued_reference_attempt(setup_data, accounts, client, monkeypatch):
    draft = draft_for(setup_data)
    queue_generation(setup_data[0], draft.id, draft.revision)
    draft.refresh_from_db()
    wakes = []
    monkeypatch.setattr("apps.references.views.local_worker_available", lambda: True)
    monkeypatch.setattr("apps.references.views.wake_local_worker", lambda: wakes.append(True))
    url = reverse("draft_action", args=[draft.id])
    data = {"operation": "resume", "revision": draft.revision}
    client.force_login(accounts["inspector"])
    assert client.post(url, data).status_code == 403
    client.force_login(setup_data[0])
    assert client.post(url, data).status_code == 302
    assert wakes == [True]
    assert draft.attempts.count() == 1


def test_http_inspector_csrf_and_cross_account_access(setup_data, accounts, client):
    admin, _, _, _ = setup_data
    draft = draft_for(setup_data)
    client.force_login(accounts["inspector"])
    routes = [
        ("get", reverse("setup"), None),
        ("post", reverse("project_create"), {"name": "Forbidden"}),
        ("post", reverse("device_create"), {}),
        ("post", reverse("reference_generate"), {}),
        ("get", reverse("reference_draft", args=[draft.id]), None),
        ("get", reverse("draft_status", args=[draft.id]), None),
        ("get", reverse("draft_image", args=[draft.id, "crop"]), None),
        ("post", reverse("review_save", args=[draft.id]), {}),
        ("post", reverse("draft_action", args=[draft.id]), {}),
    ]
    for method, url, data in routes:
        assert getattr(client, method)(url, **({"data": data} if data is not None else {})).status_code == 403
    secure = Client(enforce_csrf_checks=True)
    secure.force_login(admin)
    assert secure.post(reverse("project_create"), {"name": "No CSRF"}).status_code == 403
    other = type(admin).objects.create_user(username="other-admin", role="ADMIN", password="test password")
    client.force_login(other)
    assert client.get(reverse("reference_draft", args=[draft.id])).status_code == 403
    assert client.get(reverse("draft_image", args=[draft.id, "crop"])).status_code == 403


def test_timeout_is_unknown_and_never_automatically_retried(setup_data):
    draft = draft_for(setup_data)
    queue_generation(setup_data[0], draft.id, draft.revision)
    calls = run_mock_gateway(draft, response=httpx.ReadTimeout("simulated timeout"))
    assert len(calls) == 1
    assert draft.state == Draft.State.UNKNOWN
    assert draft.attempts.get().state == Attempt.State.UNKNOWN
    assert claim_attempt() is None


def test_malformed_provider_response_is_preserved_as_error(setup_data):
    draft = draft_for(setup_data)
    queue_generation(setup_data[0], draft.id, draft.revision)
    calls = run_mock_gateway(draft, response={"invalid": "response"})
    assert len(calls) == 1 and draft.state == Draft.State.ERROR
    attempt = draft.attempts.get()
    assert attempt.error_code and attempt.manifest
    assert not draft.current_attempt_id


def test_reference_content_is_immutable(setup_data):
    draft = ready(setup_data)
    reference = submit_reference(setup_data[0], draft.id, draft.revision, confirmed=True)
    reference.device_name = "Changed"
    with pytest.raises(ValueError, match="immutable"):
        reference.save()
    with pytest.raises(ValueError, match="immutable"):
        Reference.objects.filter(pk=reference.id).update(device_name="Changed")
    with pytest.raises(ValueError, match="deleted"):
        reference.delete()


def test_active_project_filters_and_historical_access(setup_data, client):
    admin, project, _, _ = setup_data
    draft = ready(setup_data)
    reference = submit_reference(admin, draft.id, draft.revision, confirmed=True)
    set_project_active(admin, project.id, active=False)
    client.force_login(admin)
    current = client.get(reverse("setup"))
    history = client.get(reverse("setup"), {"historical": "1"})
    assert reference.id.hex.encode() not in current.content
    assert str(reference.id).encode() in history.content
    assert client.get(reverse("reference_detail", args=[reference.id])).status_code == 200
    with pytest.raises(Reference.DoesNotExist):
        active_reference(project.id, reference.device_id)


def test_path_and_manifest_integrity(setup_data, private):
    draft = draft_for(setup_data)
    with pytest.raises(EvidenceError):
        bundle_path("drafts", "../../outside")
    path = bundle_path("drafts", draft.id)
    (path / "manifest.json").write_text("{}")
    with pytest.raises(EvidenceError):
        read_bundle("drafts", draft.id, draft.base_manifest)


def test_missing_credentials_reject_generation(setup_data, settings):
    from apps.references.worker import worker_config

    draft = draft_for(setup_data)
    settings.ABBY_CONFIG = {"base_url": "https://api.abby.abb.com", "api_key": ""}
    with pytest.raises(ValidationError, match="credentials"):
        queue_generation(setup_data[0], draft.id, draft.revision)
    with pytest.raises(ValidationError):
        worker_config()
    assert not draft.attempts.exists()


def test_database_failure_after_publication_can_be_reconciled(setup_data, monkeypatch):
    draft = ready(setup_data)
    def fail(_reference_id):
        raise OperationalError("simulated database failure")
    with monkeypatch.context() as patch:
        patch.setattr("apps.references.publication._finalize", fail)
        with pytest.raises(OperationalError):
            submit_reference(setup_data[0], draft.id, draft.revision, confirmed=True)
    reference = Reference.objects.get(draft=draft)
    assert reference.state == Reference.State.PUBLISHING
    assert recover_publications()
    recover_publications(apply=True)
    reference.refresh_from_db()
    draft.refresh_from_db()
    assert reference.state == Reference.State.ACTIVE and draft.state == Draft.State.SUBMITTED
    verified_reference(reference)


def test_gateway_rejection_keeps_attempt_and_does_not_retry(setup_data):
    draft = draft_for(setup_data)
    queue_generation(setup_data[0], draft.id, draft.revision)
    calls = run_mock_gateway(draft, response=httpx.Response(401, json={"error": "denied"}))
    assert len(calls) == 1 and draft.state == Draft.State.ERROR
    assert draft.attempts.get().error_code == "provider_auth"
    assert claim_attempt() is None


def test_cancelled_worker_marks_outcome_unknown(setup_data):
    draft = draft_for(setup_data)
    queue_generation(setup_data[0], draft.id, draft.revision)
    async def run():
        dispatched = asyncio.Event()
        async def transport(_request):
            dispatched.set()
            await asyncio.sleep(30)
        config = EngineConfig(abby=AbbyConfig(api_key="unit-test-only"))
        provider = AbbyProvider(config.abby, transport=httpx.MockTransport(transport))
        async with InspectionEngine(config, provider=provider) as engine:
            task = asyncio.create_task(process_one(engine))
            await asyncio.wait_for(dispatched.wait(), timeout=5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
    asyncio.run(run())
    draft.refresh_from_db()
    assert draft.state == Draft.State.UNKNOWN and draft.attempts.get().state == Attempt.State.UNKNOWN


def test_reviewed_annotation_differs_without_changing_source(setup_data):
    admin = setup_data[0]
    draft = draft_for(setup_data)
    queue_generation(admin, draft.id, draft.revision)
    run_mock_gateway(draft)
    data = reviewed(draft)
    data["device_id"]["text"] = "REVIEWED-ID"
    draft = save_review(admin, draft.id, draft.revision, data, "Corrected device label")
    draft = approve_review(admin, draft.id, draft.revision, confirmed=True)
    result, original = load_result(draft)
    reference = submit_reference(setup_data[0], draft.id, draft.revision, confirmed=True)
    _, files = verified_reference(reference)
    assert files["perception.json"] == original["perception.json"]
    assert files["ai-annotation.png"] == original["annotation.png"]
    assert files["annotation.png"].startswith(b"\x89PNG")
    assert files["annotation.png"] != files["ai-annotation.png"]
    assert result.schema_version == "panelsight.perception.v1"
