"""Operator-only inspection of one owned, prepared acquisition."""

import uuid
from contextlib import nullcontext

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.inspections.engine_adapter import PURPOSES, inspect_acquisition
from apps.inspections.engine_artifacts import cleanup_artifacts, store_artifacts
from apps.references.worker import WorkerBusy, worker_lock
from common.image_acquisition.exceptions import AcquisitionError
from inspection_engine import InferenceOptions, InspectionEngine, config_from_django_settings
from inspection_engine.exceptions import EngineError
from inspection_engine.providers.fake import FakeProvider


def mock_response(_request):
    """Synthetic observations for exercising the pipeline on any crop."""
    return {
        "device": {"box": [300, 200, 700, 800], "visibility": "visible",
                   "id_text": "MOCK-ID", "id_box": [400, 400, 500, 600], "id_status": "ok"},
        "ferrules": [
            {"text": "MOCK-F01", "box": [120, 300, 230, 450], "row": "upper", "status": "ok"},
            {"text": "MOCK-F02", "box": [760, 550, 880, 700], "row": "lower", "status": "ok"},
        ],
        "rows": {"upper": "present", "lower": "present"}, "device_count": 1, "issues": [],
    }


class Command(BaseCommand):
    help = "Inspect one authorized acquisition or remove a private engine test run."

    def add_arguments(self, parser):
        parser.add_argument("--owner", required=True, help="Username of the acquisition owner")
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument("--acquisition", type=uuid.UUID)
        group.add_argument("--cleanup", type=uuid.UUID, help="Remove a private test run by its run ID")
        parser.add_argument("--purpose", choices=tuple(PURPOSES))
        parser.add_argument("--live", action="store_true", help="Use the configured ABBY gateway")
        parser.add_argument("--authorize-paid-requests", action="store_true",
                            help="Explicitly authorize one paid request for this acquisition")

    def handle(self, *args, **options):
        user_model = get_user_model()
        try:
            owner = user_model._default_manager.get_by_natural_key(options["owner"])
        except user_model.DoesNotExist:
            raise CommandError("Owner not found.") from None
        if not owner.is_active:
            raise CommandError("Owner is inactive.")
        if options["cleanup"]:
            if options["live"] or options["authorize_paid_requests"] or options["purpose"]:
                raise CommandError("Cleanup does not accept inference options.")
            try:
                cleanup_artifacts(owner, options["cleanup"])
            except (OSError, ValueError, TypeError):
                raise CommandError("Private artifact run not found or invalid.") from None
            self.stdout.write("Private artifact run removed.")
            return
        if not options["purpose"]:
            raise CommandError("--purpose is required for inspection.")
        if options["live"] != options["authorize_paid_requests"]:
            raise CommandError("Live mode requires both --live and --authorize-paid-requests.")
        try:
            config = config_from_django_settings(settings)
            if options["live"]:
                if config.provider != "abby":
                    raise CommandError("ABBY must be configured for live inference.")
                config.abby.require_api_key()
                config = config.model_copy(update={
                    "concurrency": config.concurrency.model_copy(update={
                        "max_retries": 0, "max_requests_per_image": 1,
                    }),
                    "verification": config.verification.model_copy(update={"enabled": False}),
                    "cache": config.cache.model_copy(update={"enabled": False}),
                })
                engine = InspectionEngine(config)
            else:
                engine = InspectionEngine(config, provider=FakeProvider(mock_response))
            with worker_lock() if options["live"] else nullcontext():
                artifacts = inspect_acquisition(
                    owner, options["acquisition"], purpose=options["purpose"], engine=engine,
                    options=InferenceOptions(purpose=options["purpose"], use_cache=False,
                                             targeted_verification=False, max_requests=1),
                )
            run_id = store_artifacts(owner, options["acquisition"],
                                     "live" if options["live"] else "mock", artifacts)
        except (AcquisitionError, EngineError, OSError, ValueError, WorkerBusy) as exc:
            code = getattr(exc, "code", "inspection_error")
            raise CommandError(f"Inspection could not be completed ({code}).") from None
        self.stdout.write(f"Private run {run_id} · mode {('live' if options['live'] else 'mock')} "
                          f"· status {artifacts.result.status.value}")
        if artifacts.result.error:
            raise CommandError(f"Inspection returned {artifacts.result.error.code}.")
