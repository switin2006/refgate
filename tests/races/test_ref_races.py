from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import psycopg
import pytest

from refgate.core.refs import RefUpdate, update_refs
from tests.helpers import wait_until

BASE = "0" * 39 + "f"


def oid(n):
    return f"{n + 1:040x}"


@pytest.fixture
def repo(migrated_url):
    """A repo in the database only."""
    with psycopg.connect(migrated_url) as conn:
        conn.execute("INSERT INTO users (username) VALUES ('dev')")
        conn.execute("INSERT INTO repos (owner_id, name) VALUES (1, 'demo')")
    return migrated_url


def race(url, pushes):
    """Run every push at the same moment, each on its own connection."""
    # The timeout matters: if one thread cannot connect, the rest would wait forever.
    barrier = Barrier(len(pushes), timeout=30)

    def push(updates):
        with psycopg.connect(url, autocommit=True) as conn:
            barrier.wait()
            return update_refs(conn, 1, updates)

    with ThreadPoolExecutor(len(pushes)) as pool:
        return list(pool.map(push, pushes))


def all_refs(url):
    with psycopg.connect(url) as conn:
        return dict(conn.execute("SELECT name, head_oid FROM refs").fetchall())


def test_racing_updates_have_one_winner(repo):
    name = "refs/heads/main"
    race(repo, [[RefUpdate(name, None, BASE)]])
    results = race(repo, [[RefUpdate(name, BASE, oid(n + 100))] for n in range(50)])

    winners = [n for n, result in enumerate(results) if result[name] is None]
    assert len(winners) == 1
    assert all_refs(repo) == {name: oid(winners[0] + 100)}


def test_racing_creations_have_one_winner(repo):
    name = "refs/heads/new"
    results = race(repo, [[RefUpdate(name, None, oid(n))] for n in range(50)])
    assert sum(result[name] is None for result in results) == 1


def test_a_branch_and_one_nested_under_it_never_both_appear(repo):
    for n in range(20):
        parent, child = f"refs/heads/{n}", f"refs/heads/{n}/x"
        race(repo, [[RefUpdate(parent, None, oid(1))], [RefUpdate(child, None, oid(1))]] * 4)
        assert len({parent, child} & all_refs(repo).keys()) == 1


def test_overlapping_pushes_do_not_deadlock(repo):
    names = [f"refs/heads/{n}" for n in range(6)]
    race(repo, [[RefUpdate(name, None, BASE) for name in names]])
    # Deletes and updates of the same branches, listed in opposite orders.
    one = [RefUpdate(n, BASE, None if i % 2 else oid(1)) for i, n in enumerate(names)]
    two = [RefUpdate(n, BASE, oid(2) if i % 2 else None) for i, n in enumerate(names)]
    race(repo, [one, two[::-1]] * 10)


def test_100_real_pushes_from_the_same_commit(server, work):
    work.commit("base")
    work.run("push", server.url(), "main")
    commits = work.sibling_commits(100)

    def push(commit):
        return work.run("push", server.url(), f"{commit}:refs/heads/main", check=False)

    with ThreadPoolExecutor(25) as pool:
        results = list(pool.map(push, commits))

    winners = [c for c, r in zip(commits, results, strict=True) if r.returncode == 0]
    assert len(winners) == 1
    for result in results:
        # Rejected for the right reason: by the server, or by Git spotting the new head.
        assert result.returncode == 0 or "rejected" in result.stderr, result.stderr
    assert server.database_refs() == {"refs/heads/main": winners[0]}
    wait_until(lambda: server.disk_refs() == server.database_refs())
