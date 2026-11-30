"""Uvicorn service factory for the built frontend, migrations, and probes."""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from .. import config
from ..db.session import build_engine, build_session_factory
from .app import create_app

logger = logging.getLogger("uvicorn.error")
MIGRATION_LOCK_ID = 0x56494253
PROBE_HEADERS = {"Cache-Control": "no-store"}


def _upgrade_database(engine: Engine) -> str:
    try:
        connection = engine.connect()
    except SQLAlchemyError as exc:
        logger.error("startup status=db_unavailable error_type=%s", type(exc).__name__)
        raise RuntimeError("PostgreSQL is unavailable at startup") from None

    logger.info("startup status=migrating")
    try:
        with connection, connection.begin():
            alembic_config = Config(config.ROOT_DIR / "alembic.ini")
            migrations_dir = str(config.ROOT_DIR / "migrations").replace("%", "%%")
            alembic_config.set_main_option("script_location", migrations_dir)
            expected_revision = ScriptDirectory.from_config(alembic_config).get_current_head()
            if expected_revision is None:
                raise RuntimeError("No Alembic head found")

            # The lock, DDL, and revision updates share one PostgreSQL transaction.
            connection.execute(
                text("SELECT pg_advisory_xact_lock(:key)"), {"key": MIGRATION_LOCK_ID}
            )
            alembic_config.attributes["connection"] = connection
            command.upgrade(alembic_config, "head")
            if MigrationContext.configure(connection).get_current_heads() != (expected_revision,):
                raise RuntimeError("Database did not reach the Alembic head")
    except Exception as exc:
        sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
        logger.error(
            "startup status=migration_failed error_type=%s sqlstate=%s", type(exc).__name__, sqlstate
        )
        raise RuntimeError("Alembic migration to head failed") from None
    return expected_revision


def create_service_app() -> FastAPI:
    """Create the full service, keeping the development factory injectable."""
    dist = config.ROOT_DIR / "frontend" / "dist"
    index = dist / "index.html"
    if not index.is_file():
        raise RuntimeError("Build frontend/dist with npm run build before starting the service")

    business_engine = build_engine()
    # Use fresh, bounded connections independent of the business connection pool.
    check_engine = create_engine(
        business_engine.url, poolclass=NullPool, connect_args={"connect_timeout": 3}
    )
    build_sha = os.environ.get("VIBIRDING_BUILD_SHA", "").strip() or None
    build_type = "release" if build_sha else "development"

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            app.state.expected_revision = await run_in_threadpool(_upgrade_database, check_engine)
            logger.info(
                "startup status=ready migration=%s build_type=%s build_sha=%s",
                app.state.expected_revision, build_type, build_sha,
            )
            yield
        finally:
            business_engine.dispose()

    app = create_app(session_factory=build_session_factory(business_engine), lifespan=lifespan)

    @app.get("/healthz", include_in_schema=False)
    async def health() -> JSONResponse:
        return JSONResponse({"status": "alive"}, headers=PROBE_HEADERS)

    @app.get("/readyz", include_in_schema=False)
    def readiness() -> JSONResponse:
        expected_revision = app.state.expected_revision
        revisions = None
        try:
            with check_engine.connect() as connection:
                connection.execute(text("SET LOCAL statement_timeout = '2s'"))
                revisions = MigrationContext.configure(connection).get_current_heads()
        except SQLAlchemyError:
            state = "db_unavailable"
        else:
            state = "ready" if revisions == (expected_revision,) else "migration_not_at_head"
        return JSONResponse(
            {
                "status": state,
                "db_revisions": revisions,
                "expected_revision": expected_revision,
                "build_type": build_type,
                "build_sha": build_sha,
            },
            status_code=200 if state == "ready" else 503,
            headers=PROBE_HEADERS,
        )

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    @app.api_route("/observations", methods=["GET", "HEAD"], include_in_schema=False)
    def frontend_page() -> FileResponse:
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="frontend-assets")
    return app
