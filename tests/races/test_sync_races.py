from concurrent.futures import ThreadPoolExecutor
from threading import Event

import psycopg

from refgate.core import refs
from refgate.core.refs import RefUpdate, sync_repo, update_refs
from refgate.core.repos import create_repo
from refgate.git.cli import repo_path, run_git

MAIN = "refs/heads/main"


def test_a_slow_sync_cannot_overwrite_a_newer_one(migrated_url, tmp_path, monkeypatch):
    with psycopg.connect(migrated_url, autocommit=True) as conn:
        repo_id = create_repo(conn, tmp_path, "dev", "demo")
        repo = repo_path(tmp_path, repo_id)
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.test"]
        tree = run_git(repo, "mktree").strip()
        older, newer = (
            run_git(repo, *identity, "commit-tree", tree, "-m", m).strip() for m in ("1", "2")
        )
        update_refs(conn, repo_id, [RefUpdate(MAIN, None, older)])

        slow_has_read, let_slow_finish = Event(), Event()

        def pausing_run_git(*args, **kwargs):
            # The first sync has read the database by now. Hold it there.
            if not slow_has_read.is_set():
                slow_has_read.set()
                assert let_slow_finish.wait(20)
            return run_git(*args, **kwargs)

        monkeypatch.setattr(refs, "run_git", pausing_run_git)

        def sync():
            with psycopg.connect(migrated_url, autocommit=True) as own:
                sync_repo(own, tmp_path, repo_id)

        with ThreadPoolExecutor(2) as pool:
            slow = pool.submit(sync)
            try:
                assert slow_has_read.wait(20)
                update_refs(conn, repo_id, [RefUpdate(MAIN, older, newer)])
                fast = pool.submit(sync)
                try:
                    fast.result(timeout=1)  # without the lock it would finish here
                except TimeoutError:
                    pass
            finally:
                let_slow_finish.set()
            slow.result(timeout=20)
            fast.result(timeout=20)

    assert run_git(repo, "rev-parse", MAIN).strip() == newer
