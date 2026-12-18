import asyncio
import re

import pytest

from inspection_engine.providers.fake import FakeProvider
from inspection_engine.testing import primary_response, synthetic_input


def run(coro):
    return asyncio.run(coro)


def marker_of(request):
    m = re.search(r"\[(\d+)\]", request.dynamic_suffix) or re.search(r"marker to (\d+)", request.dynamic_suffix)
    return int(m.group(1))


@pytest.fixture
def sample():
    item, truth, rgb = synthetic_input()
    return item, truth, rgb


@pytest.fixture
def make_provider():
    def factory(primary=None, targeted=None, presence=None, **kw):
        def responder(req):
            if req.operation == "primary":
                return primary(req) if callable(primary) else primary
            if req.operation == "targeted_ocr":
                return targeted(req) if callable(targeted) else targeted
            return presence(req) if callable(presence) else presence
        return FakeProvider(responder, **kw)
    return factory


__all__ = ["run", "marker_of", "primary_response"]
