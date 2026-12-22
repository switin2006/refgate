import logging
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from psycopg_pool import ConnectionPool

from refgate.config import database_url

log = logging.getLogger(__name__)

HEALTH_TIMEOUT_SECONDS = 2


def create_app(db_url: str | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Opening does not wait for the database, so /health can report it as down.
        pool = ConnectionPool(
            db_url or database_url(),
            min_size=1,
            max_size=10,
            open=False,
            check=ConnectionPool.check_connection,
        )
        pool.open()
        app.state.pool = pool
        try:
            yield
        finally:
            pool.close()

    app = FastAPI(title="RefGate", lifespan=lifespan)

    @app.get("/health")
    def health(request: Request) -> JSONResponse:
        try:
            with request.app.state.pool.connection(timeout=HEALTH_TIMEOUT_SECONDS) as conn:
                conn.execute("SELECT 1")
        except psycopg.Error:  # includes PoolTimeout
            log.warning("Health check could not reach the database", exc_info=True)
            return JSONResponse({"status": "unavailable", "database": "down"}, status_code=503)
        return JSONResponse({"status": "ok", "database": "up"})

    return app
