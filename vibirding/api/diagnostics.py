"""Request correlation and allowlisted diagnostics for the Web process."""

from __future__ import annotations

import logging
import re
from contextvars import ContextVar
from enum import Enum
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

REQUEST_ID_HEADER = "X-Request-ID"
_UUID4 = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
_request_id: ContextVar[str | None] = ContextVar("web_request_id", default=None)
_logger = logging.getLogger("uvicorn.error")


class Stage(str, Enum):
    WEB = "web"
    API = "api"
    PARSE = "parse"
    DIALOGUE_QUERY = "dialogue_query"
    CONFIRM = "confirm"
    HEALTH = "healthz"
    READY = "readyz"
    STARTUP = "startup"
    MODEL_INIT = "model_init"
    MODEL_REQUEST = "model_request"
    MODEL_STRUCTURE = "model_structure"
    RECOGNITION = "recognition"


class Outcome(Enum):
    OK = ("web", "ok")
    REJECTED = ("web", "rejected")
    WEB_FAILED = ("web", "failed")
    ALIVE = ("web", "alive")
    MIGRATING = ("db", "migrating")
    READY = ("db", "ready")
    DB_UNAVAILABLE = ("db", "db_unavailable")
    MIGRATION_FAILED = ("db", "migration_failed")
    MIGRATION_NOT_AT_HEAD = ("db", "migration_not_at_head")
    MODEL_OK = ("model", "ok")
    MODEL_FAILED = ("model", "failed")
    IDENTIFIED = ("recognition", "identified")
    UNRECOGNIZED = ("recognition", "unrecognized")
    RECOGNITION_FAILED = ("recognition", "failed")

    @property
    def category(self) -> str:
        return self.value[0]

    @property
    def status(self) -> str:
        return self.value[1]


class ErrorResponse(BaseModel):
    detail: str
    category: str
    status: str


class RequestProblem(Exception):
    """An HTTP failure with a fixed, public message from Web code."""

    def __init__(self, status_code: int, detail: str, outcome: Outcome = Outcome.REJECTED):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.outcome = outcome

    def response(self, headers: dict[str, str] | None = None) -> JSONResponse:
        return JSONResponse(
            ErrorResponse(
                detail=self.detail,
                category=self.outcome.category,
                status=self.outcome.status,
            ).model_dump(),
            status_code=self.status_code,
            headers=headers,
        )


_MODEL_MESSAGES = {
    Stage.MODEL_INIT: "文字整理模型暂时不可用，请检查模型服务配置后重试。",
    Stage.MODEL_REQUEST: "文字整理模型请求失败，请稍后重试。",
    Stage.MODEL_STRUCTURE: "文字整理模型返回的格式无效，请重试整理；若仍失败，请检查模型服务。",
}
RECOGNITION_FAILED_MESSAGE = "照片识别失败，请检查照片或稍后重试整理，也可手动指定物种。"


_DIALOGUE_MODEL_MESSAGES = {
    Stage.MODEL_INIT: "查询模型暂时不可用，请检查模型服务配置后重试。",
    Stage.MODEL_REQUEST: "查询模型请求失败或超时，请稍后重试。",
    Stage.MODEL_STRUCTURE: "查询模型返回的意图无效，请重试或换一种问法。",
}


def model_failure(stage: Stage, started: float, *, dialogue: bool = False) -> RequestProblem:
    log_event(stage, Outcome.MODEL_FAILED, started)
    messages = _DIALOGUE_MODEL_MESSAGES if dialogue else _MODEL_MESSAGES
    return RequestProblem(502, messages[stage], Outcome.MODEL_FAILED)


def log_event(stage: Stage, outcome: Outcome, started: float, status_code: int | None = None) -> None:
    # Build fields only from enums, the trusted request context, and computed numbers.
    fields = [
        f"stage={stage.value}",
        f"category={outcome.category}",
        f"status={outcome.status}",
        f"elapsed_ms={round((perf_counter() - started) * 1000)}",
    ]
    if request_id := _request_id.get():
        fields.append(f"request_id={request_id}")
    if status_code is not None:
        fields.append(f"http_status={status_code}")
    failed_response = status_code is not None and status_code >= 500
    level = logging.WARNING if failed_response or outcome.status in {
        "failed", "db_unavailable", "migration_failed", "migration_not_at_head",
    } else logging.INFO
    _logger.log(level, " ".join(fields), extra={"vibirding_diagnostic": True})


def configure_web_logging() -> None:
    # These framework and dependency loggers can include paths, SQL, and payloads.
    for name in (
        "uvicorn.access", "uvicorn.asgi", "openai", "httpx", "httpcore", "sqlalchemy",
        "psycopg", "alembic", "multipart", "python_multipart", "dotenv",
    ):
        logging.getLogger(name).setLevel(logging.CRITICAL + 1)
    # ASGI servers can log preformatted tracebacks even without exc_info.
    for name in ("uvicorn.error", "uvicorn.access", "uvicorn.asgi"):
        logging.getLogger(name).addFilter(_only_diagnostics)


def _only_diagnostics(record: logging.LogRecord) -> bool:
    return getattr(record, "vibirding_diagnostic", False)


_REQUEST_STAGES = {
    ("POST", "/api/parse"): Stage.PARSE,
    ("POST", "/api/dialogue-query"): Stage.DIALOGUE_QUERY,
    ("POST", "/api/dialogue-query/confirm"): Stage.CONFIRM,
    ("POST", "/api/dialogue-query/cancel"): Stage.DIALOGUE_QUERY,
    ("POST", "/api/observations"): Stage.CONFIRM,
    ("POST", "/api/memo-reviews/confirmations"): Stage.CONFIRM,
    ("GET", "/healthz"): Stage.HEALTH,
    ("GET", "/readyz"): Stage.READY,
}


class RequestDiagnosticsMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = perf_counter()
        supplied_ids = Headers(scope=scope).getlist(REQUEST_ID_HEADER)
        request_id = (
            supplied_ids[0]
            if len(supplied_ids) == 1 and _UUID4.fullmatch(supplied_ids[0])
            else str(uuid4())
        )
        token = _request_id.set(request_id)
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        path = scope["path"]
        stage = _REQUEST_STAGES.get(
            (scope["method"], path), Stage.API if path.startswith("/api/") else Stage.WEB
        )
        status_code = None
        outcome = None

        async def correlated_send(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        async def send_problem(problem: RequestProblem) -> None:
            nonlocal outcome
            outcome = problem.outcome
            if status_code is not None:
                # Headers already went out. End the broken response without the original exception.
                raise RuntimeError("Web response interrupted") from None
            await problem.response()(scope, receive, correlated_send)

        try:
            await self.app(scope, receive, correlated_send)
        except RequestProblem as problem:
            await send_problem(problem)
        except SQLAlchemyError:
            await send_problem(RequestProblem(
                503, "数据库暂时无法访问，请稍后重试；若仍失败，请检查数据库和就绪探针。",
                Outcome.DB_UNAVAILABLE,
            ))
        except Exception:
            await send_problem(RequestProblem(
                500, "Web 服务处理失败，请稍后重试；若仍失败，请用请求 ID 定位。",
                Outcome.WEB_FAILED,
            ))
        finally:
            try:
                log_event(
                    stage,
                    outcome or state.get("diagnostic_outcome") or _http_outcome(status_code),
                    started,
                    status_code,
                )
            finally:
                _request_id.reset(token)


def _http_outcome(status_code: int | None) -> Outcome:
    if status_code is None or status_code >= 500:
        return Outcome.WEB_FAILED
    return Outcome.REJECTED if status_code >= 400 else Outcome.OK


def install_diagnostics(app: FastAPI) -> None:
    app.add_middleware(RequestDiagnosticsMiddleware)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, _exc: RequestValidationError) -> JSONResponse:
        return RequestProblem(422, "请求格式不正确，请检查输入后重试。").response()

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, exc: HTTPException) -> JSONResponse:
        detail = {
            400: "请求内容无效，请检查输入后重试。",
            404: "找不到请求的资源，请检查地址或重新选择。",
            405: "请求方法不受支持，请检查操作后重试。",
        }.get(exc.status_code, "请求未能完成，请检查操作后重试。")
        return RequestProblem(exc.status_code, detail, _http_outcome(exc.status_code)).response(exc.headers)
