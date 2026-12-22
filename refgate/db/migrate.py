"""Applies numbered SQL files in order, once each.

Run with: python -m refgate.db.migrate
"""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

import psycopg

from refgate.config import database_url

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_FILENAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")

# Any constant works, as long as nothing else in the app uses the same one.
_LOCK_KEY = 7_243_001


class MigrationError(Exception):
    pass


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.encode()).hexdigest()


def load_migrations(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    migrations = []
    for path in sorted(directory.glob("*.sql")):
        match = _FILENAME.match(path.name)
        if not match:
            raise MigrationError(f"Bad migration name: {path.name} (expected 0001_name.sql)")
        # read_text turns CRLF into LF, so checksums match on Windows and Linux.
        sql = path.read_text(encoding="utf-8")
        migrations.append(Migration(int(match[1]), path.name, sql))

    versions = [m.version for m in migrations]
    if versions != list(range(1, len(versions) + 1)):
        raise MigrationError(f"Migrations must be numbered 1, 2, 3... with no gaps: {versions}")
    return migrations


def migrate(url: str, directory: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply pending migrations and return their names."""
    migrations = load_migrations(directory)
    applied_now = []

    with psycopg.connect(url, autocommit=True) as conn:
        # Two servers starting together must not both run migrations. The lock is
        # released when the connection closes, even after a crash.
        conn.execute("SELECT pg_advisory_lock(%s)", (_LOCK_KEY,))
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version    integer PRIMARY KEY,
                name       text NOT NULL,
                checksum   text NOT NULL,
                applied_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
        applied = {
            version: (name, checksum)
            for version, name, checksum in conn.execute(
                "SELECT version, name, checksum FROM schema_migrations"
            )
        }

        unknown = applied.keys() - {m.version for m in migrations}
        if unknown:
            raise MigrationError(
                f"The database has migrations this code does not: {sorted(unknown)}"
            )
        for migration in migrations:
            if migration.version in applied and applied[migration.version] != (
                migration.name,
                migration.checksum,
            ):
                raise MigrationError(f"{migration.name} was changed after it was applied")

        for migration in migrations:
            if migration.version in applied:
                continue
            # The change and its record commit together, so a failure leaves neither.
            with conn.transaction():
                conn.execute(migration.sql)
                conn.execute(
                    "INSERT INTO schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
                    (migration.version, migration.name, migration.checksum),
                )
            applied_now.append(migration.name)

    return applied_now


if __name__ == "__main__":
    names = migrate(database_url())
    print(f"Applied: {', '.join(names)}" if names else "Database is up to date")
