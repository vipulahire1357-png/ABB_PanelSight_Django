from django.core.management.base import BaseCommand, CommandError

from apps.inspections.recovery import recover_staging
from apps.references.recovery import quarantine_staging
from apps.references.worker import WorkerBusy, worker_lock
from common.private_evidence.storage import EvidenceError


class Command(BaseCommand):
    help = "Inspect or recover interrupted panel evidence promotion."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--writers-stopped", action="store_true")

    def handle(self, *args, **options):
        if options["apply"] and not options["writers_stopped"]:
            raise CommandError("Stop web writers and workers before applying recovery.")
        try:
            with worker_lock():
                for operation in (recover_staging, quarantine_staging):
                    for message in operation(apply=options["apply"]):
                        self.stdout.write(message)
        except (WorkerBusy, EvidenceError, OSError) as exc:
            raise CommandError(str(exc)) from None
