import asyncio

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from apps.references.models import ReferenceGenerationAttempt as Attempt
from apps.references.worker import WorkerBusy, run_worker, worker_config, worker_lock
from inspection_engine.exceptions import EngineError


class Command(BaseCommand):
    help = "Process explicitly queued reference requests on one host."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Drain available requests and exit")
        parser.add_argument("--status", action="store_true")
        parser.add_argument("--poll-seconds", type=float, default=2)

    def handle(self, *args, **options):
        if options["status"]:
            for state, label in Attempt.State.choices:
                self.stdout.write(f"{label}: {Attempt.objects.filter(state=state).count()}")
            return
        if not 0.5 <= options["poll_seconds"] <= 60:
            raise CommandError("Poll interval must be between 0.5 and 60 seconds.")
        try:
            config = worker_config()
            with worker_lock():
                asyncio.run(run_worker(config, once=options["once"], poll_seconds=options["poll_seconds"]))
        except (ValueError, ValidationError, EngineError, WorkerBusy) as exc:
            raise CommandError(str(exc)) from None
        except KeyboardInterrupt:
            self.stdout.write("Worker stopped.")
