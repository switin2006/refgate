"""Serves Git over HTTP by running `git http-backend` for each request."""

import asyncio
import os
import signal
from pathlib import Path

from starlette.requests import ClientDisconnect, Request
from starlette.responses import Response
from starlette.types import Receive, Scope, Send

from refgate.config import Settings
from refgate.git.cli import base_env, repo_path

_APP_ROOT = Path(__file__).parents[2]
_CHUNK = 64 * 1024

SERVICES = ("git-upload-pack", "git-receive-pack")


class GitResponse(Response):
    """A response that streams a request through Git."""

    def __init__(
        self, request: Request, settings: Settings, repo_id: int, path: str, user: str,
        limit: asyncio.Semaphore,
    ):  # fmt: skip
        super().__init__()
        self.request = request
        self.limit = limit
        repo = repo_path(settings.data_dir, repo_id)
        headers = request.headers
        self.env = base_env() | {
            "GIT_PROJECT_ROOT": str(repo.parent),
            "GIT_HTTP_EXPORT_ALL": "1",
            "PATH_INFO": f"/{repo.name}/{path}",
            "REQUEST_METHOD": request.method,
            "QUERY_STRING": request.url.query,
            "CONTENT_TYPE": headers.get("content-type", ""),
            "HTTP_CONTENT_ENCODING": headers.get("content-encoding", ""),
            "GIT_PROTOCOL": headers.get("git-protocol", ""),
            "REMOTE_USER": user,
            # For the proc-receive hook.
            "PYTHONPATH": str(_APP_ROOT),
            "DATABASE_URL": settings.database_url,
            "REFGATE_DATA_DIR": str(settings.data_dir),
            "REFGATE_REPO_ID": str(repo_id),
        }
        if "content-length" in headers:
            self.env["CONTENT_LENGTH"] = headers["content-length"]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async with self.limit:
            process = await asyncio.create_subprocess_exec(
                "git", "http-backend",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                env=self.env,
                start_new_session=True,
            )  # fmt: skip
            # Reading and writing at the same time, so neither side can block the other.
            feeder = asyncio.create_task(self._feed(process.stdin))
            try:
                status, headers = await _read_headers(process.stdout)
                await send({"type": "http.response.start", "status": status, "headers": headers})
                while chunk := await process.stdout.read(_CHUNK):
                    await send({"type": "http.response.body", "body": chunk, "more_body": True})
                await send({"type": "http.response.body", "body": b""})
                await process.wait()
            finally:
                feeder.cancel()
                if process.returncode is None:
                    # Stops Git and anything it started. Safe at any point of a push.
                    os.killpg(process.pid, signal.SIGKILL)
                    await process.wait()

    async def _feed(self, stdin: asyncio.StreamWriter) -> None:
        try:
            async for chunk in self.request.stream():
                stdin.write(chunk)
                await stdin.drain()
        except (ClientDisconnect, ConnectionError):
            pass  # Git notices the incomplete data and rejects it
        finally:
            stdin.close()


async def _read_headers(stdout: asyncio.StreamReader) -> tuple[int, list[tuple[bytes, bytes]]]:
    status, headers = 200, []
    while line := (await stdout.readline()).rstrip(b"\r\n"):
        name, _, value = line.partition(b":")
        if name.lower() == b"status":
            status = int(value.split()[0])
        else:
            headers.append((name.lower(), value.strip()))
    if not headers and status == 200:
        return 500, []  # Git stopped without answering
    return status, headers
