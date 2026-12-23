"""Moves branches and tags. PostgreSQL decides; the refs on disk are a copy."""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import psycopg

from refgate.git.cli import repo_path, run_git

log = logging.getLogger(__name__)

MOVED = "the branch or tag has moved, fetch and try again"
ATOMIC_FAILED = "atomic push failed"


@dataclass(frozen=True)
class RefUpdate:
    name: str
    old: str | None  # None means the ref should not exist yet
    new: str | None  # None means delete


class _AtomicRollback(Exception):
    pass


def update_refs(
    conn: psycopg.Connection, repo_id: int, updates: Sequence[RefUpdate], *, atomic: bool = False
) -> dict[str, str | None]:
    """Apply compare-and-swap updates in one transaction.

    Returns the rejection reason for each ref, or None if it was accepted. The
    transaction has committed by the time this returns.
    """
    results: dict[str, str | None] = {}
    try:
        with conn.transaction():
            if any(u.old is None for u in updates):
                # Creating "a" and "a/b" at the same time must not both succeed, and
                # neither row exists yet to lock. So creations take turns per repo.
                conn.execute("SELECT 1 FROM repos WHERE id = %s FOR NO KEY UPDATE", (repo_id,))
            # Lock existing rows in name order, so overlapping pushes cannot deadlock.
            conn.execute(
                "SELECT 1 FROM refs WHERE repo_id = %s AND name = ANY(%s) ORDER BY name FOR UPDATE",
                (repo_id, [u.name for u in updates]),
            )
            # Deletions first, so one push can replace "a" with "a/b".
            for update in sorted(updates, key=lambda u: (u.new is not None, u.name)):
                results[update.name] = _apply(conn, repo_id, update)
            if atomic and any(results.values()):
                raise _AtomicRollback
    except _AtomicRollback:
        return {name: reason or ATOMIC_FAILED for name, reason in results.items()}
    return results


def _apply(conn: psycopg.Connection, repo_id: int, update: RefUpdate) -> str | None:
    if update.new is None:
        default = conn.execute(
            "SELECT 'refs/heads/' || default_branch FROM repos WHERE id = %s", (repo_id,)
        ).fetchone()
        if default and default[0] == update.name:
            return "the default branch cannot be deleted"
        changed = conn.execute(
            "DELETE FROM refs WHERE repo_id = %s AND name = %s AND head_oid = %s",
            (repo_id, update.name, update.old),
        ).rowcount
    elif update.old is None:
        # Git stores refs as files, so "a" and "a/b" cannot both exist.
        parts = update.name.split("/")
        parents = ["/".join(parts[:n]) for n in range(1, len(parts))]
        clash = conn.execute(
            "SELECT name FROM refs WHERE repo_id = %s"
            " AND (name = ANY(%s) OR starts_with(name, %s)) LIMIT 1",
            (repo_id, parents, update.name + "/"),
        ).fetchone()
        if clash:
            return f"conflicts with existing {clash[0]}"
        changed = conn.execute(
            "INSERT INTO refs (repo_id, name, head_oid) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
            (repo_id, update.name, update.new),
        ).rowcount
    else:
        changed = conn.execute(
            "UPDATE refs SET head_oid = %s, version = nextval('ref_version_seq')"
            " WHERE repo_id = %s AND name = %s AND head_oid = %s",
            (update.new, repo_id, update.name, update.old),
        ).rowcount
    if changed:
        return None

    # A retry after a crash finds its own earlier push already in place.
    current = conn.execute(
        "SELECT head_oid FROM refs WHERE repo_id = %s AND name = %s", (repo_id, update.name)
    ).fetchone()
    return None if (current[0] if current else None) == update.new else MOVED


def sync_repo(conn: psycopg.Connection, data_dir: Path, repo_id: int) -> int:
    """Make the refs on disk match PostgreSQL. Returns how many were changed.

    Always writes the current database state, so it is safe to repeat. The lock
    stops an older state being written after a newer one.
    """
    repo = repo_path(data_dir, repo_id)
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('sync_repo', %s))", (repo_id,))
        wanted = dict(
            conn.execute(
                "SELECT name, head_oid FROM refs WHERE repo_id = %s", (repo_id,)
            ).fetchall()
        )
        lines = run_git(repo, "for-each-ref", "--format=%(refname) %(objectname)").splitlines()
        on_disk = dict(line.rsplit(" ", 1) for line in lines)

        deletes = [f"delete {name}\n" for name in on_disk.keys() - wanted.keys()]
        writes = [f"update {n} {oid}\n" for n, oid in wanted.items() if on_disk.get(n) != oid]
        # Separate runs, because Git cannot swap "a" for "a/b" in one.
        for commands in (deletes, writes):
            if commands:
                run_git(repo, "update-ref", "--stdin", stdin="".join(commands))
    return len(deletes) + len(writes)


def sync_all(conn: psycopg.Connection, data_dir: Path) -> None:
    """Repair every repo. One broken repo does not stop the others."""
    for (repo_id,) in conn.execute("SELECT id FROM repos ORDER BY id").fetchall():
        try:
            changed = sync_repo(conn, data_dir, repo_id)
        except psycopg.OperationalError:
            raise
        except Exception:
            log.exception("Could not sync repo %s", repo_id)
        else:
            if changed:
                log.warning("Repaired %s refs on disk in repo %s", changed, repo_id)
