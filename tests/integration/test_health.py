from fastapi.testclient import TestClient

from refgate.api.app import create_app
from refgate.config import Settings


def settings(url, data_dir):
    return Settings(url, data_dir, dev_username="dev", dev_password="dev")


def test_health_is_ok_when_the_database_is_up(migrated_url, tmp_path):
    with TestClient(create_app(settings(migrated_url, tmp_path))) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "up"}


def test_health_reports_503_when_the_database_is_down(tmp_path):
    # Nothing listens on port 1.
    url = "postgresql://user:secret@127.0.0.1:1/none"
    with TestClient(create_app(settings(url, tmp_path))) as client:
        response = client.get("/health")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "database": "down"}
