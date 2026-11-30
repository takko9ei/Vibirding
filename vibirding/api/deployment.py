"""Uvicorn service factory for the built frontend, migrations, and probes."""

from __future__ import annotations

import os
import re
from contextlib import asynccontextmanager
from time import perf_counter

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from .. import config
from ..db.session import build_engine, build_session_factory
from .app import create_app
from .diagnostics import Outcome, Stage, configure_web_logging, log_event

MIGRATION_LOCK_ID = 0x56494253
PROBE_HEADERS = {"Cache-Control": "no-store"}


def _upgrade_database(engine: Engine) -> tuple[str, frozenset[str]]:
    started = perf_counter()
    try:
        connection = engine.connect()
    except SQLAlchemyError:
        log_event(Stage.STARTUP, Outcome.DB_UNAVAILABLE, started)
        raise RuntimeError("PostgreSQL is unavailable at startup") from None

    log_event(Stage.STARTUP, Outcome.MIGRATING, started)
    try:
        with connection, connection.begin():
            alembic_config = Config(config.ROOT_DIR / "alembic.ini")
            migrations_dir = str(config.ROOT_DIR / "migrations").replace("%", "%%")
            alembic_config.set_main_option("script_location", migrations_dir)
            scripts = ScriptDirectory.from_config(alembic_config)
            expected_revision = scripts.get_current_head()
            if expected_revision is None:
                raise RuntimeError("No Alembic head found")
            known_revisions = frozenset(script.revision for script in scripts.walk_revisions())

            # The lock, DDL, and revision updates share one PostgreSQL transaction.
            connection.execute(
                text("SELECT pg_advisory_xact_lock(:key)"), {"key": MIGRATION_LOCK_ID}
            )
            alembic_config.attributes["connection"] = connection
            command.upgrade(alembic_config, "head")
            if MigrationContext.configure(connection).get_current_heads() != (expected_revision,):
                raise RuntimeError("Database did not reach the Alembic head")
    except Exception:
        log_event(Stage.STARTUP, Outcome.MIGRATION_FAILED, started)
        raise RuntimeError("Alembic migration to head failed") from None
    return expected_revision, known_revisions


def create_service_app() -> FastAPI:
    """Create the full service, keeping the development factory injectable."""
    configure_web_logging()
    started = perf_counter()
    dist = config.ROOT_DIR / "frontend" / "dist"
    index = dist / "index.html"
    if not index.is_file():
        log_event(Stage.STARTUP, Outcome.WEB_FAILED, started)
        raise SystemExit(1)

    try:
        business_engine = build_engine()
        # Use fresh, bounded connections independent of the business connection pool.
        check_engine = create_engine(
            business_engine.url, poolclass=NullPool, connect_args={"connect_timeout": 3}
        )
    except Exception:
        log_event(Stage.STARTUP, Outcome.DB_UNAVAILABLE, started)
        raise SystemExit(1) from None
    configured_sha = os.environ.get("VIBIRDING_BUILD_SHA", "").strip()
    build_sha = configured_sha if re.fullmatch(r"[0-9a-f]{40}", configured_sha) else None
    build_type = "release" if build_sha else "development"

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            app.state.expected_revision, app.state.known_revisions = await run_in_threadpool(
                _upgrade_database, check_engine
            )
            log_event(Stage.STARTUP, Outcome.READY, started)
            yield
        finally:
            business_engine.dispose()

    try:
        app = create_app(session_factory=build_session_factory(business_engine), lifespan=lifespan)
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="frontend-assets")
    except Exception:
        log_event(Stage.STARTUP, Outcome.WEB_FAILED, started)
        raise SystemExit(1) from None

    @app.get("/healthz", include_in_schema=False)
    async def health(request: Request) -> JSONResponse:
        request.state.diagnostic_outcome = Outcome.ALIVE
        return JSONResponse({"status": Outcome.ALIVE.status}, headers=PROBE_HEADERS)

    @app.get("/readyz", include_in_schema=False)
    def readiness(request: Request) -> JSONResponse:
        expected_revision = app.state.expected_revision
        revisions = None
        try:
            with check_engine.connect() as connection:
                connection.execute(text("SET LOCAL statement_timeout = '2s'"))
                revisions = MigrationContext.configure(connection).get_current_heads()
        except SQLAlchemyError:
            outcome = Outcome.DB_UNAVAILABLE
        else:
            outcome = Outcome.READY if revisions == (expected_revision,) else Outcome.MIGRATION_NOT_AT_HEAD
            if not app.state.known_revisions.issuperset(revisions):
                revisions = None
        request.state.diagnostic_outcome = outcome
        return JSONResponse(
            {
                "status": outcome.status,
                "db_revisions": revisions,
                "expected_revision": expected_revision,
                "build_type": build_type,
                "build_sha": build_sha,
            },
            status_code=200 if outcome is Outcome.READY else 503,
            headers=PROBE_HEADERS,
        )

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    @app.api_route("/observations", methods=["GET", "HEAD"], include_in_schema=False)
    @app.api_route("/life-list", methods=["GET", "HEAD"], include_in_schema=False)
    def frontend_page() -> FileResponse:
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app
