import pytest
from django.contrib.auth import get_user_model

from apps.accounts.models import Role

PASSWORD = "Copper panel orchid 74!"


def pytest_addoption(parser):
    parser.addoption("--browser", action="store_true", help="Run Chrome end-to-end tests")


def pytest_collection_modifyitems(config, items):
    if not config.getoption("--browser"):
        for item in items:
            if "browser" in item.keywords:
                item.add_marker(pytest.mark.skip(reason="Use --browser to run Chrome tests"))


@pytest.fixture
def accounts(db):
    users = get_user_model().objects
    return {
        "admin": users.create_user(username="admin", password=PASSWORD, role=Role.ADMIN),
        "inspector": users.create_user(username="inspector", password=PASSWORD, role=Role.INSPECTOR),
    }
