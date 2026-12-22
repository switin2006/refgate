from fastapi.testclient import TestClient

from refgate.api.app import create_app


def test_health_is_ok_when_the_database_is_up(db_url):
    with TestClient(create_app(db_url)) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "up"}


def test_health_reports_503_when_the_database_is_down():
    # Nothing listens on port 1.
    with TestClient(create_app("postgresql://user:secret@127.0.0.1:1/none")) as client:
        response = client.get("/health")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "database": "down"}
