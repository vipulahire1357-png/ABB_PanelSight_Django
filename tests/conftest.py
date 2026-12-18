import pytest
from django.contrib.auth import get_user_model

from apps.accounts.models import Role

PASSWORD = "Copper panel orchid 74!"


@pytest.fixture
def accounts(db):
    users = get_user_model().objects
    return {
        "admin": users.create_user(username="admin", password=PASSWORD, role=Role.ADMIN),
        "inspector": users.create_user(username="inspector", password=PASSWORD, role=Role.INSPECTOR),
    }
