"""The normal git command against a real server."""

import os

import httpx2
import psycopg
import pytest

from refgate.core.refs import RefUpdate, update_refs
from tests.helpers import Work


def test_push_then_clone_gives_the_same_files(server, work, tmp_path):
    first = work.commit("one")
    work.run("push", server.url(), "main")
    second = work.commit("two")
    work.run("tag", "v1")
    work.run("push", server.url(), "main", "v1")

    expected = {"refs/heads/main": second, "refs/tags/v1": second}
    assert server.database_refs() == server.disk_refs() == expected

    clone = Work(tmp_path / "clone")
    clone.run("clone", "-q", server.url(), ".")
    assert clone.head() == second
    assert (clone.path / "file.txt").read_text() == "two"
    assert first in clone.run("log", "--format=%H").stdout


def test_large_push(server, work, tmp_path):
    # Over 1 MB, Git streams the upload in chunks instead of sending it at once.
    data = os.urandom(5_000_000)
    (work.path / "big.bin").write_bytes(data)
    work.commit("big")
    work.run("push", server.url(), "main")

    clone = Work(tmp_path / "clone")
    clone.run("clone", "-q", server.url(), ".")
    assert (clone.path / "big.bin").read_bytes() == data


def test_fetch_gets_only_what_changed(server, work, tmp_path):
    work.commit("one")
    work.run("push", server.url(), "main")
    clone = Work(tmp_path / "clone")
    clone.run("clone", "-q", server.url(), ".")
    head = work.commit("two")
    work.run("push", server.url(), "main")

    clone.run("pull", "-q")
    assert clone.head() == head


def test_push_from_an_outdated_copy_is_rejected(server, work):
    base = work.commit("base")
    work.run("push", server.url(), "main")
    mine, theirs = work.sibling_commits(2)
    # Moves the branch in PostgreSQL only. Git still sees the old value on disk, so
    # the client sends the push and the compare-and-swap has to stop it.
    with psycopg.connect(server.db_url, autocommit=True) as conn:
        update_refs(conn, 1, [RefUpdate("refs/heads/main", base, theirs)])

    result = work.run("push", server.url(), f"{mine}:refs/heads/main", check=False)
    assert result.returncode != 0
    assert "has moved" in result.stderr
    assert server.database_refs() == {"refs/heads/main": theirs}


def test_branches_can_be_created_deleted_and_force_pushed(server, work):
    work.commit("one")
    work.run("push", server.url(), "main", "main:feature")
    work.run("commit", "-q", "--amend", "-m", "rewritten")
    assert work.run("push", server.url(), "main:feature", check=False).returncode != 0
    work.run("push", "--force", server.url(), "main:feature")
    assert server.database_refs()["refs/heads/feature"] == work.head()

    work.run("push", server.url(), ":feature")
    assert "refs/heads/feature" not in server.database_refs()
    assert server.disk_refs() == server.database_refs()


@pytest.mark.parametrize("atomic", [False, True])
def test_atomic_push_is_all_or_nothing(server, work, atomic):
    work.commit("one")
    work.run("push", server.url(), "main", "main:taken")
    head = work.commit("two")
    # "taken/x" clashes with "taken", so only one of the two updates is allowed.
    options = ["--atomic"] if atomic else []
    result = work.run("push", *options, server.url(), "main", "main:taken/x", check=False)

    assert result.returncode != 0
    assert "conflicts with existing refs/heads/taken" in result.stderr
    assert (server.database_refs()["refs/heads/main"] == head) is not atomic


def test_one_push_can_replace_a_branch_with_one_nested_under_it(server, work):
    head = work.commit("one")
    work.run("push", server.url(), "main", "main:a")
    work.run("push", server.url(), ":a", "main:a/b")
    expected = {"refs/heads/main": head, "refs/heads/a/b": head}
    assert server.database_refs() == server.disk_refs() == expected


@pytest.mark.parametrize(
    ("refspec", "reason"),
    [
        (":main", "default branch"),
        ("main:refs/secret/x", "only branches and tags"),
        ("main^{tree}:refs/heads/tree", "must point to a commit"),
        ("main:refs/heads/" + "x" * 230, "too long"),
    ],
)
def test_invalid_updates_are_rejected(server, work, refspec, reason):
    work.commit("one")
    work.run("push", server.url(), "main")
    before = server.database_refs()
    result = work.run("push", server.url(), refspec, check=False)
    assert result.returncode != 0
    assert reason in result.stderr
    assert server.database_refs() == before == server.disk_refs()


def test_wrong_password_cannot_read_or_write(server, work):
    work.commit("one")
    work.run("push", server.url(), "main")
    url = server.url(password="wrong")
    assert work.run("ls-remote", url, check=False).returncode != 0
    assert work.run("push", url, "main:other", check=False).returncode != 0
    assert server.create_repo("x", auth=("dev", "wrong")).status_code == 401
    assert list(server.database_refs()) == ["refs/heads/main"]


def test_repo_names(server):
    assert server.create_repo("DEMO").status_code == 409
    for bad in ["", "../x", "a/b", ".hidden", "-x", "x.git", "a b", "a\n", "x" * 101]:
        assert server.create_repo(bad).status_code == 422, bad


def test_unknown_repos_and_plain_file_access_are_refused(server, work):
    assert work.run("ls-remote", server.url("missing"), check=False).returncode != 0
    auth = ("dev", "dev")
    assert httpx2.get(server.url() + "/info/refs", auth=auth).status_code == 403
    assert httpx2.get(server.url() + "/HEAD", auth=auth).status_code in (404, 405)
    assert httpx2.get(server.url() + "/config", auth=auth).status_code in (404, 405)
