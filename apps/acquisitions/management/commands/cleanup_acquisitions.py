from django.core.management.base import BaseCommand, CommandError

from common.image_acquisition.exceptions import IntegrityFailure
from common.image_acquisition.services import cleanup_expired


class Command(BaseCommand):
    help = "Remove expired temporary image acquisitions and their private files."

    def handle(self, *args, **options):
        try:
            count = cleanup_expired()
        except (OSError, IntegrityFailure) as exc:
            raise CommandError("Cleanup failed. Check private storage permissions and retry.") from exc
        self.stdout.write(f"Removed {count} expired acquisitions.")
