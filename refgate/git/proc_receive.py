"""The proc-receive hook: Git calls this to move refs during a push.

See docs/proc-receive.md for how Git behaves around it.
"""

import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import BinaryIO

import psycopg

from refgate.core import refs
from refgate.core.refs import RefUpdate
from refgate.git.cli import repo_path, run_git

log = logging.getLogger("refgate.proc_receive")

_ZERO = "0" * 40
_MAX_REF_BYTES = 200  # each part becomes a file name, which has a limit


def _read_section(stream: BinaryIO) -> list[bytes]:
    packets = []
    while True:
        header = stream.read(4)
        if len(header) != 4:
            raise EOFError("Git closed the connection")
        length = int(header, 16)
        if length == 0:
            return packets
        packets.append(stream.read(length - 4).rstrip(b"\n"))


def _write_section(stream: BinaryIO, packets: Sequence[bytes]) -> None:
    for packet in packets:
        stream.write(b"%04x" % (len(packet) + 4) + packet)
    stream.write(b"0000")
    stream.flush()


def check_update(repo: Path, update: RefUpdate) -> str | None:
    """Checks Git skips when a hook handles the ref. Returns a reason to reject."""
    if not update.name.startswith(("refs/heads/", "refs/tags/")):
        return "only branches and tags can be pushed"
    if len(update.name.encode(errors="surrogateescape")) > _MAX_REF_BYTES:
        return "name is too long"
    if not update.name.isprintable():
        return "invalid name"
    # Prints the name back, tidied. A valid name comes back unchanged.
    normal = run_git(repo, "check-ref-format", "--normalize", update.name, check=False)
    if normal.rstrip("\n") != update.name:
        return "invalid name"
    if update.new is not None:
        kind = run_git(repo, "cat-file", "-t", update.new, check=False).strip()
        if not kind:
            return "object is missing"
        if update.name.startswith("refs/heads/") and kind != "commit":
            return "a branch must point to a commit"
    return None


def receive(
    conn: psycopg.Connection,
    data_dir: Path,
    repo_id: int,
    updates: Sequence[RefUpdate],
    atomic: bool,
) -> dict[str, str | None]:
    if len({u.name for u in updates}) != len(updates):
        return {u.name: "listed more than once" for u in updates}

    repo = repo_path(data_dir, repo_id)
    results = {u.name: check_update(repo, u) for u in updates}
    valid = [u for u in updates if results[u.name] is None]
    if atomic and len(valid) != len(updates):
        return {name: reason or refs.ATOMIC_FAILED for name, reason in results.items()}

    if valid:
        results |= refs.update_refs(conn, repo_id, valid, atomic=atomic)
        try:
            # Also after a rejection: the client may have been shown an old ref.
            refs.sync_repo(conn, data_dir, repo_id)
        except Exception:
            # The push is already committed. The reconciler will fix the disk.
            log.exception("Could not sync repo %s after a push", repo_id)
    return results


def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer

    version, _, capabilities = _read_section(stdin)[0].partition(b"\0")
    if version != b"version=1":
        raise RuntimeError(f"Unsupported proc-receive version: {version!r}")
    atomic = b"atomic" in capabilities.split()
    _write_section(stdout, [b"version=1\0atomic" if atomic else b"version=1"])

    updates = []
    for line in _read_section(stdin):
        old, new, name = line.decode(errors="surrogateescape").split(" ", 2)
        updates.append(
            RefUpdate(name, None if old == _ZERO else old, None if new == _ZERO else new)
        )

    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
        results = receive(
            conn,
            Path(os.environ["REFGATE_DATA_DIR"]),
            int(os.environ["REFGATE_REPO_ID"]),
            updates,
            atomic,
        )
    lines = [f"ng {name} {why}" if why else f"ok {name}" for name, why in results.items()]
    _write_section(stdout, [line.encode(errors="surrogateescape") for line in lines])


if __name__ == "__main__":
    main()
