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
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .. import config
from ..db.session import build_engine, build_session_factory
from .app import create_app
from .diagnostics import (
    Outcome,
    RequestDiagnosticsMiddleware,
    RequestProblem,
    Stage,
    configure_web_logging,
    log_event,
)

MIGRATION_LOCK_ID = 0x56494253
PROBE_HEADERS = {"Cache-Control": "no-store"}


async def _reject_cross_origin(_scope: Scope, _receive: Receive, _send: Send) -> None:
    raise RequestProblem(403, "请从同一 Vibirding 页面发起写入。")


class PrivateWebAccess:
    """Protect browser requests after the private gateway has authorized the device."""

    def __init__(self, app: ASGIApp):
        self.app = app
        self.reject_cross_origin = RequestDiagnosticsMiddleware(_reject_cross_origin)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_private(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                if headers.get("cache-control") != "no-store":
                    headers["Cache-Control"] = "private, no-store"
                headers["Cross-Origin-Resource-Policy"] = "same-origin"
            await send(message)

        target = self.app
        if scope["method"] not in {"GET", "HEAD", "OPTIONS"}:
            # The gateway preserves Host. Uvicorn trusts forwarded scheme only from loopback.
            headers = Headers(scope=scope)
            expected_origin = f'{scope["scheme"]}://{headers.get("host", "")}'
            if any(origin != expected_origin for origin in headers.getlist("origin")) or any(
                site in {"cross-site", "same-site"} for site in headers.getlist("sec-fetch-site")
            ):
                target = self.reject_cross_origin
        await target(scope, receive, send_private)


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
        app.add_middleware(PrivateWebAccess)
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
    @app.api_route("/outings", methods=["GET", "HEAD"], include_in_schema=False)
    @app.api_route("/dialogue-query", methods=["GET", "HEAD"], include_in_schema=False)
    def frontend_page() -> FileResponse:
        return FileResponse(index)

    return app
