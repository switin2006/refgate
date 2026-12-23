"""Runs the git command. Never goes through a shell."""

import os
import subprocess
from pathlib import Path

HOOKS_DIR = Path(__file__).parent / "hooks"
MAX_PUSH_BYTES = 256 * 1024 * 1024

# Settings every hosted repo gets.
_REPO_CONFIG = {
    # Hand every ref update to our hook. Git then never moves a ref by itself.
    "receive.procReceiveRefs": "refs",
    "core.hooksPath": str(HOOKS_DIR),
    "receive.maxInputSize": str(MAX_PUSH_BYTES),
    "receive.fsckObjects": "true",
    # Git must not prune: an object may be in use by PostgreSQL while the ref on
    # disk is still out of date.
    "gc.auto": "0",
    "receive.autogc": "false",
    "http.getanyfile": "false",
}


class GitError(Exception):
    pass


def base_env() -> dict[str, str]:
    """A small environment, without any GIT_* variables from a calling hook."""
    return {
        "PATH": os.environ.get("PATH", os.defpath),
        "LC_ALL": "C.UTF-8",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
    }


def repo_path(data_dir: Path, repo_id: int) -> Path:
    return data_dir / "repos" / f"{repo_id}.git"


def run_git(repo: Path, *args: str, stdin: str = "", check: bool = True) -> str:
    result = subprocess.run(  # noqa: S603
        ["git", f"--git-dir={repo}", *args],  # noqa: S607
        input=stdin.encode(),
        capture_output=True,
        env=base_env(),
    )
    if check and result.returncode != 0:
        raise GitError(f"git {args[0]} failed: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout.decode(errors="replace")


def init_repo(repo: Path, default_branch: str) -> None:
    repo.parent.mkdir(parents=True, exist_ok=True)
    run_git(
        repo, "init", "--quiet", "--bare", "--object-format=sha1", "--template=",
        f"--initial-branch={default_branch}",
    )  # fmt: skip
    for key, value in _REPO_CONFIG.items():
        run_git(repo, "config", key, value)
