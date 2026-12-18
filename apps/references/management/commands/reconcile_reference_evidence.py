from django.core.management.base import BaseCommand, CommandError

from apps.references.evidence import EvidenceError
from apps.references.recovery import quarantine_staging, recover_promotions, recover_publications
from apps.references.worker import WorkerBusy, worker_lock


class Command(BaseCommand):
    help = "Inspect or recover interrupted reference evidence publication."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Apply the reported recovery actions")
        parser.add_argument("--writers-stopped", action="store_true", help="Confirm all web writers are stopped")

    def handle(self, *args, **options):
        if options["apply"] and not options["writers_stopped"]:
            raise CommandError("Stop all web writers and workers, then pass --writers-stopped.")
        try:
            with worker_lock():
                for operation in (recover_promotions, recover_publications, quarantine_staging):
                    for message in operation(apply=options["apply"]):
                        self.stdout.write(message)
        except (EvidenceError, WorkerBusy, OSError) as exc:
            raise CommandError(str(exc)) from None
