import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx2
import psycopg

from refgate.git.cli import repo_path, run_git

USER = PASSWORD = "dev"


def wait_until(check, seconds=15):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "Timed out waiting"
        time.sleep(0.05)


class Server:
    """A real RefGate server in its own process, so it can be killed."""

    def __init__(self, db_url: str, data_dir: Path):
        self.db_url = db_url
        self.data_dir = data_dir
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.start()

    def start(self):
        self.process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "--factory", "refgate.api.app:create_app",
             "--port", str(self.port), "--log-level", "warning"],
            env=os.environ | {
                "DATABASE_URL": self.db_url,
                "REFGATE_DATA_DIR": str(self.data_dir),
                "REFGATE_DEV_USERNAME": USER,
                "REFGATE_DEV_PASSWORD": PASSWORD,
                "REFGATE_RECONCILE_SECONDS": "3600",  # only the run at startup
            },
        )  # fmt: skip
        wait_until(self._is_up)

    def _is_up(self):
        assert self.process.poll() is None, "The server stopped while starting"
        try:
            return httpx2.get(f"http://127.0.0.1:{self.port}/health").status_code == 200
        except httpx2.TransportError:
            return False

    def kill(self):
        self.process.send_signal(signal.SIGKILL)
        self.process.wait()

    def url(self, repo="demo", user=USER, password=PASSWORD):
        return f"http://{user}:{password}@127.0.0.1:{self.port}/{USER}/{repo}.git"

    def create_repo(self, name="demo", auth=(USER, PASSWORD)):
        return httpx2.post(
            f"http://127.0.0.1:{self.port}/api/repos", json={"name": name}, auth=auth
        )

    def database_refs(self) -> dict[str, str]:
        with psycopg.connect(self.db_url) as conn:
            return dict(conn.execute("SELECT name, head_oid FROM refs").fetchall())

    def disk_refs(self, repo_id=1) -> dict[str, str]:
        repo = repo_path(self.data_dir, repo_id)
        out = run_git(repo, "for-each-ref", "--format=%(refname) %(objectname)")
        return dict(line.split(" ") for line in out.splitlines())


class Work:
    """A normal local Git repo, as a user would have."""

    def __init__(self, path: Path):
        self.path = path
        path.mkdir(parents=True, exist_ok=True)

    def run(self, *args, check=True):
        result = subprocess.run(
            ["git", *args],
            cwd=self.path,
            capture_output=True,
            text=True,
            timeout=120,
            env={
                "PATH": os.environ["PATH"],
                "HOME": str(self.path),
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.test",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.test",
            },
        )  # fmt: skip
        if check:
            assert result.returncode == 0, result.stderr
        return result

    def init(self):
        self.run("init", "-q", "-b", "main")
        return self

    def commit(self, message, name="file.txt", content=None) -> str:
        (self.path / name).write_text(content or message)
        self.run("add", ".")
        self.run("commit", "-q", "-m", message)
        return self.head()

    def head(self) -> str:
        return self.run("rev-parse", "HEAD").stdout.strip()

    def sibling_commits(self, count) -> list[str]:
        """Different commits that all start from the current one."""
        return [
            self.run(
                "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", f"sibling {n}"
            ).stdout.strip()
            for n in range(count)
        ]
