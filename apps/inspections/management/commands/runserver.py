"""Run Django's development server with optional in-process queue processing."""

from django.contrib.staticfiles.management.commands.runserver import Command as DjangoRunserver

from apps.inspections.local_worker import enable_local_worker, stop_local_worker


class Command(DjangoRunserver):
    def inner_run(self, *args, **options):
        enable_local_worker()
        try:
            return super().inner_run(*args, **options)
        finally:
            stop_local_worker()
