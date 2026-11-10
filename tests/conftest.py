import pytest
from fastapi.testclient import TestClient

from oncall import db, retrieval
from oncall.api import create_app
from oncall.config import Settings


@pytest.fixture
def settings(tmp_path):
    return Settings(database_url="sqlite://", report_dir=str(tmp_path), chat_webhook_url="", embedded_worker=False)


@pytest.fixture
def engine(settings):
    e = db.make_engine(settings.database_url)
    db.init(e)
    retrieval.seed_postmortems(settings.knowledge_dir, e)
    return e


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c


WEBHOOK = {"Authorization": "Bearer change-me-webhook"}
ADMIN = {"Authorization": "Bearer change-me-admin"}
