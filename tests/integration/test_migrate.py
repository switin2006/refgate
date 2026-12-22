from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from refgate.db.migrate import MigrationError, load_migrations, migrate


def write(directory, name, sql):
    (directory / name).write_text(sql, encoding="utf-8")


def query(url, statement):
    with psycopg.connect(url) as conn:
        return conn.execute(statement).fetchall()


def test_applies_in_order_and_only_once(db_url, tmp_path):
    write(tmp_path, "0001_create.sql", "CREATE TABLE t (id int);")
    write(tmp_path, "0002_fill.sql", "INSERT INTO t VALUES (1); INSERT INTO t VALUES (2);")

    assert migrate(db_url, tmp_path) == ["0001_create.sql", "0002_fill.sql"]
    assert migrate(db_url, tmp_path) == []
    assert query(db_url, "SELECT id FROM t ORDER BY id") == [(1,), (2,)]


def test_failed_migration_leaves_nothing_behind_and_can_be_retried(db_url, tmp_path):
    write(tmp_path, "0001_ok.sql", "CREATE TABLE a (id int);")
    write(tmp_path, "0002_bad.sql", "CREATE TABLE b (id int); SELECT 1/0;")

    with pytest.raises(psycopg.errors.DivisionByZero):
        migrate(db_url, tmp_path)
    assert query(db_url, "SELECT to_regclass('a') IS NULL, to_regclass('b') IS NULL") == [
        (False, True)
    ]
    assert query(db_url, "SELECT version FROM schema_migrations") == [(1,)]

    write(tmp_path, "0002_bad.sql", "CREATE TABLE b (id int);")
    assert migrate(db_url, tmp_path) == ["0002_bad.sql"]


def test_servers_starting_together_apply_each_migration_once(db_url, tmp_path):
    # The sleep keeps the first runner busy while the others arrive.
    write(tmp_path, "0001_slow.sql", "CREATE TABLE t (id int); SELECT pg_sleep(0.3);")

    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: migrate(db_url, tmp_path), range(8)))

    assert sorted(results) == [[]] * 7 + [["0001_slow.sql"]]


def test_rejects_a_migration_edited_after_it_was_applied(db_url, tmp_path):
    write(tmp_path, "0001_create.sql", "CREATE TABLE t (id int);")
    migrate(db_url, tmp_path)
    write(tmp_path, "0001_create.sql", "CREATE TABLE t (id bigint);")

    with pytest.raises(MigrationError, match="changed after"):
        migrate(db_url, tmp_path)


def test_rejects_a_database_newer_than_the_code(db_url, tmp_path):
    write(tmp_path, "0001_create.sql", "CREATE TABLE t (id int);")
    migrate(db_url, tmp_path)
    (tmp_path / "0001_create.sql").unlink()

    with pytest.raises(MigrationError, match="does not"):
        migrate(db_url, tmp_path)


@pytest.mark.parametrize("names", [["1_short.sql"], ["0002_gap.sql"], ["0001_a.sql", "0001_b.sql"]])
def test_rejects_bad_numbering(tmp_path, names):
    for name in names:
        write(tmp_path, name, "SELECT 1;")
    with pytest.raises(MigrationError):
        load_migrations(tmp_path)


def test_line_endings_do_not_change_the_checksum(tmp_path):
    path = tmp_path / "0001_a.sql"
    path.write_bytes(b"SELECT 1;\nSELECT 2;\n")
    unix = load_migrations(tmp_path)[0].checksum
    path.write_bytes(b"SELECT 1;\r\nSELECT 2;\r\n")
    assert load_migrations(tmp_path)[0].checksum == unix


def test_the_real_migrations_apply(db_url):
    assert migrate(db_url) == [m.name for m in load_migrations()]
