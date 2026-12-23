"""Kill the hook, then the server, at each step of a push."""

import pytest

from refgate.git.cli import repo_path, run_git
from tests.helpers import Work, wait_until

# Replaces one function in the hook with one that kills the process.
CRASHING_HOOK = """#!/usr/bin/env python
import os, signal
from refgate.core import refs
from refgate.git import proc_receive

def die(*args, **kwargs):
    os.kill(os.getpid(), signal.SIGKILL)

refs.{function} = die
proc_receive.main()
"""


def crash_in(server, tmp_path, function):
    hooks = tmp_path / "crashing-hooks"
    hooks.mkdir()
    hook = hooks / "proc-receive"
    hook.write_text(CRASHING_HOOK.format(function=function))
    hook.chmod(0o755)
    run_git(repo_path(server.data_dir, 1), "config", "core.hooksPath", str(hooks))


def restore_hook(server):
    from refgate.git.cli import HOOKS_DIR

    run_git(repo_path(server.data_dir, 1), "config", "core.hooksPath", str(HOOKS_DIR))


@pytest.fixture
def pushed(server, work):
    work.commit("one")
    work.run("push", server.url(), "main", "main:old")
    return work.head()


def test_crash_before_the_commit_changes_nothing(server, work, pushed, tmp_path):
    crash_in(server, tmp_path, "update_refs")
    work.commit("two")
    assert work.run("push", server.url(), "main", check=False).returncode != 0

    server.kill()
    server.start()
    assert server.database_refs()["refs/heads/main"] == pushed
    assert server.disk_refs() == server.database_refs()

    restore_hook(server)
    work.run("push", server.url(), "main")
    assert server.database_refs()["refs/heads/main"] == work.head()


def test_crash_after_the_commit_is_repaired_on_restart(server, work, pushed, tmp_path):
    crash_in(server, tmp_path, "sync_repo")
    head = work.commit("two")
    # An update, a creation and a deletion, all committed but none written to disk.
    refspecs = ["main", "main:new", ":old"]
    assert work.run("push", server.url(), *refspecs, check=False).returncode != 0

    expected = {"refs/heads/main": head, "refs/heads/new": head}
    assert server.database_refs() == expected
    assert server.disk_refs() == {"refs/heads/main": pushed, "refs/heads/old": pushed}

    server.kill()
    server.start()
    wait_until(lambda: server.disk_refs() == expected)
    clone = Work(tmp_path / "clone")
    clone.run("clone", "-q", server.url(), ".")
    assert clone.head() == head


def test_retry_after_a_crash_succeeds_without_a_restart(server, work, pushed, tmp_path):
    crash_in(server, tmp_path, "sync_repo")
    head = work.commit("two")
    assert work.run("push", server.url(), "main", check=False).returncode != 0

    restore_hook(server)
    work.run("push", server.url(), "main")
    assert server.database_refs()["refs/heads/main"] == head
    assert server.disk_refs() == server.database_refs()


def test_missing_hook_rejects_the_push(server, work, pushed, tmp_path):
    run_git(repo_path(server.data_dir, 1), "config", "core.hooksPath", str(tmp_path / "none"))
    work.commit("two")
    assert work.run("push", server.url(), "main", check=False).returncode != 0
    assert server.disk_refs() == server.database_refs()
    assert server.database_refs()["refs/heads/main"] == pushed
