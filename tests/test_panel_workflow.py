import asyncio
import json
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
from apps.inspections.jobs import claim_device_attempt, recover_device_processing, retry_device
from apps.inspections.management.commands.inspect_acquisition import mock_response
from apps.inspections.models import (
    DeviceInspection,
    DeviceInspectionAttempt,
    PanelInspection,
    PreparedDevice,
)
from apps.inspections.recovery import recover_staging
from apps.inspections.submissions import load_comparison_input, submit_panel
from apps.inspections.worker import process_device_claimed, run_unified, unified_config
from apps.inspections.workspaces import (
    WorkspaceConflict,
    create_workspace,
    readiness,
    rebind_device,
    remove_device,
    stage_device,
)
from apps.projects.services import create_device, create_project, set_project_active, update_device
from apps.references.generation import queue_generation
from apps.references.publication import (
    approve_review,
    clone_reference,
    set_reference_active,
    submit_reference,
)
from apps.references.worker import WorkerBusy, worker_lock
from common.image_acquisition.exceptions import AcquisitionError
from common.image_acquisition.services import cleanup_expired
from common.private_evidence.storage import EvidenceError, bundle_path
from inspection_engine import InspectionEngine
from inspection_engine.providers.abby import AbbyProvider
from inspection_engine.providers.fake import FakeProvider
from tests.panel_helpers import acquisition, publish_reference, stage, workspace_for
from tests.test_reference_workflow import draft_for

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def panel_data(accounts, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.EVIDENCE_ROOT = tmp_path / "evidence"
    settings.REFERENCE_LIVE_ENABLED = True
    settings.INSPECTION_LIVE_ENABLED = True
    settings.INFERENCE_PROVIDER = "abby"
    settings.ABBY_CONFIG = {"base_url": "https://api.abby.abb.com", "api_key": "unit-test-only", "model": "test"}
    settings.INSPECTION_ENGINE = {}
    admin, inspector = accounts["admin"], accounts["inspector"]
    project = create_project(admin, "INLVS")
    devices = [create_device(admin, project.id, "VMR-1"), create_device(admin, project.id, "Fuse"),
               create_device(admin, project.id, "MCB", mandatory=False)]
    refs = [publish_reference(admin, project, d) for d in devices[:2]]
    return admin, inspector, project, devices, refs


def prepared_panel(data, panel_id="INLVS-P001"):
    _, inspector, project, devices, _ = data
    workspace = workspace_for(inspector, project, panel_id)
    staged = [stage(inspector, workspace, device) for device in devices[:2]]
    workspace.refresh_from_db()
    return workspace, staged


def transport_response(body=None):
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(body or mock_response(None))},
                                                  "finish_reason": "stop"}], "model": "test"})


def process_attempts(config, *, response=None, fake=False, delay=0):
    calls = []
    inflight = {"current": 0, "maximum": 0}

    async def transport(request):
        calls.append(request)
        inflight["current"] += 1
        inflight["maximum"] = max(inflight["maximum"], inflight["current"])
        try:
            await asyncio.sleep(delay)
            if isinstance(response, BaseException):
                raise response
            return response if isinstance(response, httpx.Response) else transport_response(response)
        finally:
            inflight["current"] -= 1

    def factory(cfg):
        provider = (FakeProvider(mock_response) if fake else
                    AbbyProvider(cfg.abby, transport=httpx.MockTransport(transport)))
        return InspectionEngine(cfg, provider=provider)

    asyncio.run(run_unified(config, references=False, inspections=True, once=True, engine_factory=factory))
    return calls, inflight["maximum"]


def test_workspace_identity_and_active_project(panel_data):
    admin, inspector, project, devices, _ = panel_data
    key = uuid.uuid4()
    workspace = create_workspace(inspector, project.id, "INLVS-P001", key)
    assert create_workspace(inspector, project.id, "inlvs-p001", key).id == workspace.id
    with pytest.raises(WorkspaceConflict):
        create_workspace(inspector, project.id, "OTHER", key)
    for invalid in ("", "../x", "a b", "a" * 81):
        with pytest.raises(ValidationError):
            workspace_for(inspector, project, invalid)
    with pytest.raises(PermissionDenied):
        readiness(admin, workspace.id)
    set_project_active(admin, project.id, active=False)
    with pytest.raises(ValidationError):
        workspace_for(inspector, project, "OTHER")
    assert not readiness(inspector, workspace.id)["ready"]


def test_eligibility_and_mandatory_without_reference(panel_data):
    admin, inspector, project, devices, _ = panel_data
    missing = create_device(admin, project.id, "Terminal Block")
    workspace = workspace_for(inspector, project)
    state = readiness(inspector, workspace.id)
    assert {d.id for d, _, _ in state["eligible"]} == {d.id for d in devices[:2]}
    assert missing.id in {d.id for d in state["missing"]}
    assert any("Inspection Setup" in issue for issue in state["issues"])
    with pytest.raises(ValidationError):
        stage(inspector, workspace, missing)
    update_device(admin, missing.id, active=False, mandatory=True)
    assert missing.id not in {d.id for d in readiness(inspector, workspace.id)["mandatory"]}


def test_staging_multiple_replace_rebind_remove_and_stale(panel_data):
    admin, inspector, project, devices, _ = panel_data
    workspace = workspace_for(inspector, project)
    first = stage(inspector, workspace, devices[0])
    with pytest.raises(WorkspaceConflict):
        stage(inspector, workspace, devices[0])
    workspace.refresh_from_db()
    old_revision = workspace.revision
    second = stage(inspector, workspace, devices[1])
    with pytest.raises(WorkspaceConflict):
        remove_device(inspector, workspace.id, first.id, revision=old_revision)
    replacement = stage(inspector, workspace, devices[0], replaces=first.id)
    first.refresh_from_db()
    assert first.state == PreparedDevice.State.SUPERSEDED and first.id != replacement.id
    workspace.refresh_from_db()
    with pytest.raises(WorkspaceConflict):
        rebind_device(inspector, workspace.id, replacement.id, revision=workspace.revision, device_id=devices[1].id)
    other = create_project(admin, "Other")
    foreign = create_device(admin, other.id, "Foreign")
    with pytest.raises(ValidationError):
        rebind_device(inspector, workspace.id, replacement.id, revision=workspace.revision, device_id=foreign.id)
    remove_device(inspector, workspace.id, second.id, revision=workspace.revision)
    workspace.refresh_from_db()
    rebind_device(inspector, workspace.id, replacement.id, revision=workspace.revision, device_id=devices[1].id)
    assert devices[0].id in {d.id for d in readiness(inspector, workspace.id)["missing"]}


def test_stage_idempotency_promotion_expiry_and_tamper(panel_data):
    _, inspector, project, devices, _ = panel_data
    workspace = workspace_for(inspector, project)
    item, key = acquisition(inspector), uuid.uuid4()
    first = stage(inspector, workspace, devices[0], item=item, key=key)
    assert stage_device(inspector, workspace.id, revision=1, device_id=devices[0].id,
                        acquisition_id=item.id, operation_key=key).id == first.id
    with pytest.raises(WorkspaceConflict):
        stage_device(inspector, workspace.id, revision=1, device_id=devices[1].id,
                     acquisition_id=item.id, operation_key=key)
    Acquisition.objects.filter(pk=item.id).update(expires_at=timezone.now() - timedelta(seconds=1))
    cleanup_expired()
    assert readiness(inspector, workspace.id, verify_evidence=True)["staged"][0].id == first.id
    (bundle_path("inspection-staged", first.id) / "crop.png").write_bytes(b"tampered")
    assert not readiness(inspector, workspace.id, verify_evidence=True)["ready"]


def test_wrong_purpose_expired_owner_and_corruption(panel_data):
    admin, inspector, project, devices, _ = panel_data
    workspace = workspace_for(inspector, project)
    setup = acquisition(admin, "setup")
    with pytest.raises(AcquisitionError):
        stage(inspector, workspace, devices[0], item=setup)
    admin_workspace = workspace_for(admin, project, "ADMIN-P001")
    with pytest.raises(AcquisitionError):
        stage(admin, admin_workspace, devices[0], item=setup)
    inspection = acquisition(inspector)
    Acquisition.objects.filter(pk=inspection.id).update(expires_at=timezone.now() - timedelta(seconds=1))
    with pytest.raises(AcquisitionError):
        stage(inspector, workspace, devices[0], item=inspection)
    with pytest.raises(PermissionDenied):
        stage_device(admin, workspace.id, revision=1, device_id=devices[0].id,
                     acquisition_id=inspection.id, operation_key=uuid.uuid4())


def test_submission_requires_mandatory_and_live_configuration(panel_data, settings):
    _, inspector, project, devices, _ = panel_data
    workspace = workspace_for(inspector, project)
    stage(inspector, workspace, devices[0])
    workspace.refresh_from_db()
    with pytest.raises(ValidationError):
        submit_panel(inspector, workspace.id, revision=workspace.revision)
    stage(inspector, workspace, devices[1])
    workspace.refresh_from_db()
    settings.INSPECTION_LIVE_ENABLED = False
    with pytest.raises(ValidationError):
        submit_panel(inspector, workspace.id, revision=workspace.revision)
    settings.INSPECTION_LIVE_ENABLED = True
    settings.ABBY_CONFIG = {"api_key": ""}
    with pytest.raises(ValidationError):
        submit_panel(inspector, workspace.id, revision=workspace.revision)


@pytest.mark.parametrize("change", ["archive", "deactivate", "tamper_reference", "tamper_crop"])
def test_submission_revalidates_configuration_and_evidence(panel_data, change):
    admin, inspector, project, devices, refs = panel_data
    workspace, staged = prepared_panel(panel_data)
    if change == "archive":
        set_project_active(admin, project.id, active=False)
    elif change == "deactivate":
        update_device(admin, devices[0].id, active=False, mandatory=True)
    elif change == "tamper_reference":
        (bundle_path("references", refs[0].id) / "reference.json").write_bytes(b"tampered")
    else:
        (bundle_path("inspection-staged", staged[0].id) / "crop.png").write_bytes(b"tampered")
    with pytest.raises((ValidationError, WorkspaceConflict)):
        submit_panel(inspector, workspace.id, revision=workspace.revision)
    assert not PanelInspection.objects.exists()


def test_submission_idempotency_and_duplicate_panel(panel_data):
    _, inspector, project, _, _ = panel_data
    workspace, staged = prepared_panel(panel_data)
    duplicate = workspace_for(inspector, project, "inlvs-p001")
    panel = submit_panel(inspector, workspace.id, revision=workspace.revision)
    assert submit_panel(inspector, workspace.id, revision=1).id == panel.id
    assert panel.devices.count() == 2 and len(panel.expectations) == 2
    assert all(x["mandatory"] for x in panel.expectations)
    with pytest.raises((ValidationError, WorkspaceConflict)):
        submit_panel(inspector, duplicate.id, revision=duplicate.revision)
    with pytest.raises(WorkspaceConflict):
        workspace_for(inspector, project, "inlvs-p001")
    staged[0].refresh_from_db()
    assert staged[0].state == PreparedDevice.State.ATTACHED
    with pytest.raises(ValueError):
        staged[0].save(update_fields=["device_name"])
    workspace.panel_id = "CHANGED"
    with pytest.raises(ValueError):
        workspace.save()
    with pytest.raises(WorkspaceConflict):
        remove_device(inspector, workspace.id, staged[0].id, revision=workspace.revision)


def test_concurrent_submit_creates_one_panel_and_one_attempt_per_device(panel_data):
    _, inspector, _, _, _ = panel_data
    workspace, _ = prepared_panel(panel_data)

    def submit():
        close_old_connections()
        try:
            return submit_panel(inspector, workspace.id, revision=workspace.revision).id
        except (WorkspaceConflict, OperationalError, IntegrityError, ValidationError):
            return None
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _: submit(), range(3)))
    assert len({r for r in results if r}) == 1
    assert PanelInspection.objects.count() == 1
    assert DeviceInspectionAttempt.objects.count() == 2


def test_reference_change_requires_revalidation_and_remains_pinned(panel_data):
    admin, inspector, _, _, refs = panel_data
    workspace, staged = prepared_panel(panel_data)
    draft = clone_reference(admin, refs[0].id, uuid.uuid4())
    draft = approve_review(admin, draft.id, draft.revision, confirmed=True)
    new = submit_reference(admin, draft.id, draft.revision, confirmed=True)
    assert not readiness(inspector, workspace.id)["ready"]
    with pytest.raises(ValidationError):
        submit_panel(inspector, workspace.id, revision=workspace.revision)
    rebind_device(inspector, workspace.id, staged[0].id, revision=workspace.revision, device_id=staged[0].device_id)
    workspace.refresh_from_db()
    panel = submit_panel(inspector, workspace.id, revision=workspace.revision)
    set_reference_active(admin, new.id, active=False)
    device = panel.devices.get(device_id=staged[0].device_id)
    assert device.reference_id == new.id and device.reference_version == 2
    with pytest.raises(ValueError):
        device.device_name = "changed"
        device.save()


def test_processing_concurrency_and_verified_comparison_input(panel_data):
    _, inspector, _, _, refs = panel_data
    workspace, _ = prepared_panel(panel_data)
    panel = submit_panel(inspector, workspace.id, revision=workspace.revision)
    config = unified_config(references=False, inspections=True)
    calls, maximum = process_attempts(config, delay=1)
    assert len(calls) == 2 and maximum == 2
    panel.refresh_from_db()
    assert panel.state == PanelInspection.State.COMPLETE
    for device in panel.devices.all():
        assert device.current_attempt.error_code == ""
        data = load_comparison_input(inspector, panel.id, device.id)
        assert data.metadata["reference_id"] in {str(r.id) for r in refs}
        assert data.metadata["schema_version"] == "panelsight.comparison_input.v1"
        assert data.perception.request_id == str(device.current_attempt_id)
        assert data.inspection_crop and data.reference_crop
    with pytest.raises(PermissionDenied):
        load_comparison_input(panel_data[0], panel.id, panel.devices.first().id)
    with pytest.raises(WorkspaceConflict):
        retry_device(inspector, panel.id, device.id, device.current_attempt_id)
    assert process_attempts(config)[0] == []
    payload = json.loads(calls[0].content)
    assert "VMR-1" not in json.dumps(payload) and "MOCK-ID" not in json.dumps(payload)
    other = panel.devices.exclude(pk=device.id).first()
    DeviceInspection.objects.filter(pk=device.id).update(current_attempt_id=other.current_attempt_id)
    with pytest.raises(EvidenceError):
        load_comparison_input(inspector, panel.id, device.id)


def test_four_devices_share_one_request_limit(panel_data):
    admin, inspector, project, devices, _ = panel_data
    extra = [devices[2], create_device(admin, project.id, "Terminal Block", mandatory=False)]
    for device in extra:
        publish_reference(admin, project, device)
    workspace = workspace_for(inspector, project)
    for device in [*devices[:2], *extra]:
        stage(inspector, workspace, device)
    workspace.refresh_from_db()
    panel = submit_panel(inspector, workspace.id, revision=workspace.revision)
    config = unified_config(references=False, inspections=True)
    config = config.model_copy(update={"concurrency": config.concurrency.model_copy(
        update={"max_concurrent_images": 4, "max_concurrent_requests": 2})})
    calls, maximum = process_attempts(config, delay=1)
    assert len(calls) == 4 and maximum == 2
    assert panel.devices.filter(state=DeviceInspection.State.COMPLETE).count() == 4


def test_unknown_retry_only_failed_device_and_recovery(panel_data):
    _, inspector, _, _, _ = panel_data
    workspace, _ = prepared_panel(panel_data)
    panel = submit_panel(inspector, workspace.id, revision=workspace.revision)
    config = unified_config(references=False, inspections=True)
    process_attempts(config, response=httpx.ReadTimeout("test"))
    device = panel.devices.first()
    assert device.state == DeviceInspection.State.UNKNOWN
    with pytest.raises(WorkspaceConflict):
        retry_device(inspector, panel.id, device.id, device.current_attempt_id)
    old = device.current_attempt_id
    retry_device(inspector, panel.id, device.id, old, acknowledge_unknown=True, reconciliation_note="Gateway checked")
    with pytest.raises(WorkspaceConflict):
        retry_device(inspector, panel.id, device.id, old, acknowledge_unknown=True, reconciliation_note="Again")
    calls, _ = process_attempts(config)
    assert len(calls) == 1 and device.attempts.count() == 2
    device.refresh_from_db()
    assert device.state == DeviceInspection.State.COMPLETE
    assert panel.devices.exclude(pk=device.id).first().state == DeviceInspection.State.UNKNOWN


@pytest.mark.parametrize("mode", ["malformed", "fake", "interrupted"])
def test_processing_errors_never_publish_trusted_perception(panel_data, mode):
    _, inspector, _, _, _ = panel_data
    workspace, _ = prepared_panel(panel_data)
    panel = submit_panel(inspector, workspace.id, revision=workspace.revision)
    config = unified_config(references=False, inspections=True)
    if mode == "interrupted":
        claim_device_attempt()
        recover_device_processing()
        assert panel.devices.filter(state=DeviceInspection.State.UNKNOWN).count() == 1
    elif mode == "fake":
        process_attempts(config, fake=True)
        assert panel.devices.filter(state=DeviceInspection.State.ERROR).count() == 2
    else:
        process_attempts(config, response=httpx.Response(200, json={"choices": []}))
        assert panel.devices.exclude(state=DeviceInspection.State.COMPLETE).count() == 2
    device = panel.devices.first()
    with pytest.raises(ValidationError):
        load_comparison_input(inspector, panel.id, device.id)


def test_partial_perception_preserved_and_requires_attention(panel_data):
    _, inspector, _, _, _ = panel_data
    workspace, _ = prepared_panel(panel_data)
    panel = submit_panel(inspector, workspace.id, revision=workspace.revision)
    body = mock_response(None)
    body["device"]["id_text"] = None
    body["device"]["id_status"] = "unreadable"
    process_attempts(unified_config(references=False, inspections=True), response=body)
    panel.refresh_from_db()
    assert panel.state == PanelInspection.State.ATTENTION
    device = panel.devices.first()
    assert device.state in {DeviceInspection.State.PARTIAL, DeviceInspection.State.REVIEW}
    assert load_comparison_input(inspector, panel.id, device.id).perception.issues


def test_cancelled_device_work_requires_reconciliation(panel_data):
    _, inspector, _, _, _ = panel_data
    workspace, _ = prepared_panel(panel_data)
    panel = submit_panel(inspector, workspace.id, revision=workspace.revision)
    attempt_id = claim_device_attempt()

    async def run():
        started = asyncio.Event()

        async def blocked(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()

        task = asyncio.create_task(process_device_claimed(None, attempt_id, inspector=blocked))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    attempt = DeviceInspectionAttempt.objects.get(pk=attempt_id)
    assert attempt.state == DeviceInspectionAttempt.State.UNKNOWN
    assert panel.devices.filter(state=DeviceInspection.State.UNKNOWN).count() == 1


def test_recovery_complete_and_incomplete_promotions(panel_data, monkeypatch):
    import apps.inspections.workspaces as module

    _, inspector, project, devices, _ = panel_data
    workspace = workspace_for(inspector, project)
    original = module._finish_promotion
    monkeypatch.setattr(module, "_finish_promotion", lambda *args: (_ for _ in ()).throw(RuntimeError("crash")))
    with pytest.raises(RuntimeError):
        stage(inspector, workspace, devices[0])
    monkeypatch.setattr(module, "_finish_promotion", original)
    assert recover_staging() and recover_staging(apply=True)
    assert readiness(inspector, workspace.id)["staged"][0].device_id == devices[0].id
    monkeypatch.setattr(module, "write_bundle", lambda *args: (_ for _ in ()).throw(EvidenceError("disk")))
    with pytest.raises(EvidenceError):
        stage(inspector, workspace, devices[1])
    recover_staging(apply=True)
    assert PreparedDevice.objects.filter(state=PreparedDevice.State.ABANDONED).count() == 1


def test_unified_worker_shares_lock_and_reference_queue(panel_data):
    admin, inspector, project, devices, _ = panel_data
    workspace, _ = prepared_panel(panel_data)
    panel = submit_panel(inspector, workspace.id, revision=workspace.revision)
    item = acquisition(admin, "setup")
    draft = draft_for((admin, project, devices[0], item))
    queue_generation(admin, draft.id, draft.revision)
    config = unified_config(references=True, inspections=True)
    calls = []

    async def transport(request):
        calls.append(request)
        await asyncio.sleep(0.5)
        return transport_response()

    def factory(cfg):
        return InspectionEngine(cfg, provider=AbbyProvider(cfg.abby, transport=httpx.MockTransport(transport)))

    with worker_lock():
        with pytest.raises(WorkerBusy), worker_lock():
            pass
        asyncio.run(run_unified(config, references=True, inspections=True, once=True, engine_factory=factory))
    assert len(calls) == 3
    draft.refresh_from_db()
    panel.refresh_from_db()
    assert draft.state == "review" and panel.state == "complete"


def test_http_owner_scope_csrf_and_refresh(panel_data, client):
    admin, inspector, project, devices, _ = panel_data
    workspace, staged = prepared_panel(panel_data)
    url = reverse("panel_workspace", args=[workspace.id])
    client.force_login(inspector)
    response = client.get(url)
    assert response.status_code == 200 and b"data-image-acquisition" not in response.content
    assert b"Inspect Panel" in response.content
    image_url = reverse("panel_prepared_image", args=[workspace.id, staged[0].id])
    assert client.get(image_url).status_code == 200
    client.force_login(admin)
    assert client.get(url).status_code == 403 and client.get(image_url).status_code == 403
    assert client.get(reverse("setup")).status_code == 200
    client.force_login(inspector)
    assert client.get(reverse("setup")).status_code == 403
    action_url = reverse("panel_workspace_action", args=[workspace.id])
    secure = Client(enforce_csrf_checks=True)
    secure.force_login(inspector)
    assert secure.post(action_url, json.dumps({"action": "submit", "revision": workspace.revision}),
                       content_type="application/json").status_code == 403
    response = client.post(action_url, json.dumps({"action": "submit", "revision": workspace.revision}),
                           content_type="application/json")
    assert response.status_code == 200
    progress = response.json()["url"]
    assert client.get(progress).status_code == 200
    assert client.get(progress + "status/").json()["counts"]["queued"] == 2
    assert client.get(progress).status_code == 200 and DeviceInspectionAttempt.objects.count() == 2
    client.force_login(admin)
    assert client.get(progress).status_code == 403


def test_resume_panel_worker_requires_owner_and_preserves_attempts(panel_data, client, monkeypatch):
    admin, inspector, _, _, _ = panel_data
    workspace, _ = prepared_panel(panel_data)
    panel = submit_panel(inspector, workspace.id, revision=workspace.revision)
    wakes = []
    monkeypatch.setattr("apps.inspections.views.local_worker_available", lambda: True)
    monkeypatch.setattr("apps.inspections.views.wake_local_worker", lambda: wakes.append(True))
    url = reverse("panel_resume", args=[panel.id])
    client.force_login(admin)
    assert client.post(url).status_code == 403
    client.force_login(inspector)
    assert client.post(url).status_code == 302
    assert wakes == [True]
    assert sum(d.attempts.count() for d in panel.devices.all()) == 2


def test_workspace_renders_shared_acquisition_limits(panel_data, client, settings):
    _, inspector, project, _, _ = panel_data
    workspace = workspace_for(inspector, project)
    client.force_login(inspector)
    response = client.get(reverse("panel_workspace", args=[workspace.id]))
    assert b"data-image-acquisition" in response.content
    assert f'data-max-bytes="{settings.IMAGE_MAX_BYTES}"'.encode() in response.content
    assert f'data-min-crop="{settings.IMAGE_MIN_CROP_SIDE}"'.encode() in response.content
    assert b"Submit" in response.content
