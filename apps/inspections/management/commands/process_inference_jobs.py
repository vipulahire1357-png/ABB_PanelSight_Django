import asyncio

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from apps.inspections.models import DeviceInspectionAttempt
from apps.inspections.worker import run_unified, unified_config, worker_lock
from apps.references.models import ReferenceGenerationAttempt
from apps.references.worker import WorkerBusy
from inspection_engine.exceptions import EngineError


class Command(BaseCommand):
    help = "Process reference and panel perception jobs with the shared single-host engine."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Drain enabled queues and exit")
        parser.add_argument("--status", action="store_true", help="Show queue counts without inference")
        parser.add_argument("--poll-seconds", type=float, default=2)

    def handle(self, *args, **options):
        if options["status"]:
            for label, model in (("Reference", ReferenceGenerationAttempt), ("Device", DeviceInspectionAttempt)):
                for state, display in model.State.choices:
                    self.stdout.write(f"{label} {display}: {model.objects.filter(state=state).count()}")
            return
        if not 0.5 <= options["poll_seconds"] <= 60:
            raise CommandError("Poll interval must be between 0.5 and 60 seconds.")
        references, inspections = settings.REFERENCE_LIVE_ENABLED, settings.INSPECTION_LIVE_ENABLED
        try:
            config = unified_config(references=references, inspections=inspections)
            with worker_lock():
                asyncio.run(run_unified(config, references=references, inspections=inspections,
                                        once=options["once"], poll_seconds=options["poll_seconds"]))
        except (ValueError, ValidationError, EngineError, WorkerBusy) as exc:
            raise CommandError(str(exc)) from None
        except KeyboardInterrupt:
            self.stdout.write("Worker stopped.")
