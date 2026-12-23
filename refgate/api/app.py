import asyncio
import logging
import secrets
from contextlib import asynccontextmanager
from typing import Annotated

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from psycopg_pool import ConnectionPool
from pydantic import BaseModel

from refgate.config import Settings
from refgate.core import refs, repos
from refgate.git.http import SERVICES, GitResponse

log = logging.getLogger(__name__)

HEALTH_TIMEOUT_SECONDS = 2
# Each push opens its own database connection, so this must stay well below
# PostgreSQL's max_connections (100 by default).
MAX_CONCURRENT_PUSHES = 20
MAX_CONCURRENT_FETCHES = 20


class NewRepo(BaseModel):
    name: str


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Opening does not wait for the database, so /health can report it as down.
        pool = ConnectionPool(
            settings.database_url,
            min_size=1,
            max_size=10,
            open=False,
            kwargs={"autocommit": True},
            check=ConnectionPool.check_connection,
        )
        pool.open()
        app.state.pool = pool
        reconciler = asyncio.create_task(_reconcile_forever(pool, settings))
        try:
            yield
        finally:
            reconciler.cancel()
            await run_in_threadpool(pool.close)

    app = FastAPI(title="RefGate", lifespan=lifespan)
    basic = HTTPBasic(realm="RefGate")
    pushes = asyncio.Semaphore(MAX_CONCURRENT_PUSHES)
    fetches = asyncio.Semaphore(MAX_CONCURRENT_FETCHES)

    def current_user(credentials: Annotated[HTTPBasicCredentials, Depends(basic)]) -> str:
        name_ok = secrets.compare_digest(
            credentials.username.encode(), settings.dev_username.encode()
        )
        password_ok = secrets.compare_digest(
            credentials.password.encode(), settings.dev_password.encode()
        )
        if not (name_ok and password_ok):
            raise HTTPException(401, headers={"WWW-Authenticate": 'Basic realm="RefGate"'})
        return settings.dev_username

    User = Annotated[str, Depends(current_user)]

    @app.get("/health")
    def health(request: Request) -> JSONResponse:
        try:
            with request.app.state.pool.connection(timeout=HEALTH_TIMEOUT_SECONDS) as conn:
                conn.execute("SELECT 1")
        except psycopg.Error:  # includes PoolTimeout
            log.warning("Health check could not reach the database", exc_info=True)
            return JSONResponse({"status": "unavailable", "database": "down"}, status_code=503)
        return JSONResponse({"status": "ok", "database": "up"})

    @app.post("/api/repos", status_code=201)
    def create_repo(body: NewRepo, request: Request, user: User) -> dict[str, str]:
        with request.app.state.pool.connection() as conn:
            try:
                repos.create_repo(conn, settings.data_dir, user, body.name)
            except repos.InvalidName as error:
                raise HTTPException(
                    422, "Use letters, numbers, dots, dashes and underscores"
                ) from error
            except repos.AlreadyExists as error:
                raise HTTPException(409, "You already have a repo with that name") from error
        return {
            "owner": user,
            "name": body.name,
            "clone_url": f"{request.base_url}{user}/{body.name}.git",
        }

    def find_repo(owner: str, name: str, request: Request, user: User) -> int:
        with request.app.state.pool.connection() as conn:
            repo_id = repos.find_repo(conn, owner, name)
        if repo_id is None:
            raise HTTPException(404, "Repo not found")
        return repo_id

    RepoId = Annotated[int, Depends(find_repo)]

    @app.get("/{owner}/{name}.git/info/refs", include_in_schema=False)
    async def git_info_refs(request: Request, repo_id: RepoId, user: User, service: str = ""):
        if service not in SERVICES:
            raise HTTPException(403, "Please use a Git client that supports smart HTTP")
        return GitResponse(request, settings, repo_id, "info/refs", user, fetches)

    @app.post("/{owner}/{name}.git/{service}", include_in_schema=False)
    async def git_service(request: Request, repo_id: RepoId, user: User, service: str):
        if service not in SERVICES:
            raise HTTPException(404)
        limit = pushes if service == "git-receive-pack" else fetches
        return GitResponse(request, settings, repo_id, service, user, limit)

    return app


async def _reconcile_forever(pool: ConnectionPool, settings: Settings) -> None:
    """Repair refs on disk at startup and then on a timer."""

    def run() -> None:
        with pool.connection() as conn:
            refs.sync_all(conn, settings.data_dir)

    while True:
        try:
            await run_in_threadpool(run)
        except Exception:
            log.exception("Reconciler failed and will try again")
        await asyncio.sleep(settings.reconcile_seconds)
