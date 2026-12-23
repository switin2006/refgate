import re
from pathlib import Path

import psycopg

from refgate.git.cli import init_repo, repo_path

_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,99}")


class InvalidName(Exception):
    pass


class AlreadyExists(Exception):
    pass


def create_repo(conn: psycopg.Connection, data_dir: Path, owner: str, name: str) -> int:
    if not _NAME.fullmatch(name) or name.lower().endswith(".git"):
        raise InvalidName(name)
    with conn.transaction():
        conn.execute("INSERT INTO users (username) VALUES (%s) ON CONFLICT DO NOTHING", (owner,))
        row = conn.execute(
            "INSERT INTO repos (owner_id, name) SELECT id, %s FROM users WHERE username = %s"
            " ON CONFLICT DO NOTHING RETURNING id, default_branch",
            (name, owner),
        ).fetchone()
        if row is None:
            raise AlreadyExists(name)
        # Before the commit, so a repo in the database always has its folder. A crash
        # here leaves an unused folder, and its ID is never given out again.
        init_repo(repo_path(data_dir, row[0]), row[1])
    return row[0]


def find_repo(conn: psycopg.Connection, owner: str, name: str) -> int | None:
    row = conn.execute(
        "SELECT r.id FROM repos r JOIN users u ON u.id = r.owner_id"
        " WHERE u.username = %s AND lower(r.name) = lower(%s)",
        (owner, name),
    ).fetchone()
    return row[0] if row else None
