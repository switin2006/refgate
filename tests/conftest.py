import os
import uuid

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from refgate.db.migrate import migrate
from tests.helpers import Server, Work


@pytest.fixture
def db_url():
    """A new, empty PostgreSQL database for one test."""
    server = os.environ.get("TEST_DATABASE_URL")
    if not server:
        pytest.fail("TEST_DATABASE_URL is not set. Run: docker compose run --rm --build test")

    name = f"refgate_test_{uuid.uuid4().hex}"
    with psycopg.connect(server, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            yield make_conninfo(server, dbname=name)
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture
def migrated_url(db_url):
    migrate(db_url)
    return db_url


@pytest.fixture
def server(migrated_url, tmp_path):
    server = Server(migrated_url, tmp_path / "data")
    try:
        assert server.create_repo().status_code == 201
        yield server
    finally:
        server.kill()


@pytest.fixture
def work(tmp_path):
    return Work(tmp_path / "work").init()
