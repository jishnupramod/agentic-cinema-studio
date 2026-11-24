import pytest
from fastapi.testclient import TestClient

from studio.app import create_app

KEY = "k" * 64


@pytest.fixture
def studio_root(tmp_path):
    (tmp_path / "films").mkdir()
    (tmp_path / "stories").mkdir()
    return tmp_path


@pytest.fixture
def make_client(studio_root):
    def make(root=None, **kw):
        app = create_app(root or studio_root, KEY, port=8787, **kw)
        c = TestClient(app, base_url="http://127.0.0.1:8787")
        c.cookies.set("studio_key_8787", KEY)
        return c
    return make


@pytest.fixture
def client(make_client):
    return make_client()
