import pytest
from fastapi.testclient import TestClient

from shop import api


@pytest.fixture
def client():
    api.store.reset()
    return TestClient(api.app)

