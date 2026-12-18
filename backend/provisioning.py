import getpass
import os
import warnings


def initialize():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "panelsight.settings.runtime")
    import django

    django.setup()
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    executor = MigrationExecutor(connection)
    if executor.migration_plan(executor.loader.graph.leaf_nodes()):
        raise RuntimeError("Run python manage.py migrate before managing accounts.")


def read_password():
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            password = getpass.getpass("New password (minimum 14 characters): ")
            confirmation = getpass.getpass("Confirm password: ")
    except (getpass.GetPassWarning, EOFError) as exc:
        raise RuntimeError("A secure interactive terminal is required.") from exc
    if password != confirmation:
        raise RuntimeError("Passwords do not match.")
    return password
