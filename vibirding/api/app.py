"""FastAPI factory for v2 media, parse, and observation management."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from threading import Lock
from time import perf_counter
from typing import Annotated, Protocol
from uuid import UUID

from fastapi import (
    FastAPI,
    File,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.staticfiles import StaticFiles
from openai import APIError, APIResponseValidationError
from starlette.types import Lifespan

from .. import config
from ..db.session import SessionFactory, build_session_factory
from ..llm.deepseek_client import DeepSeekClient, DeepSeekError
from ..schemas import (
    BatchWriteResult,
    BirdIdResult,
    ConfirmedBatch,
    DraftObservation,
    LifeListResponse,
    LifeListReviewRequest,
    LifeListReviewResult,
    LifeListSpeciesResponse,
    MediaUploadResponse,
    ModelResponse,
    ObservationCreateRequest,
    ObservationDetail,
    ObservationListResponse,
    ObservationUpdateRequest,
    ParseRequest,
    ParseResult,
    QuickMemoParseResult,
    SpeciesSearchResponse,
)
from ..services.assembly import ParseAssemblyError, ParseAssemblyService
from ..services.batch import (
    BatchConfirmationError,
    BatchMediaConflictError,
    BatchMediaNotFoundError,
    BatchTokenConflictError,
    BatchWriteService,
    MemoReviewContinuationError,
    MemoReviewNotFoundError,
)
from ..services.dialogue_query import (
    DialogueClarification,
    DialogueFollowup,
    DialogueModelOutputError,
    DialogueQueryError,
    DialogueQueryService,
    DialogueQuestion,
    DialogueResult,
)
from ..services.dialogue_write import (
    DialogueWriteError,
    DialogueWriteModelError,
    DialogueWriteService,
    WriteCancelled,
    WriteClarification,
    WriteConfirmation,
    WriteConfirmed,
    WritePreview,
    WriteSelection,
    WriteToken,
)
from ..services.life_list import LifeListReviewConflictError, LifeListService, LifeListSpeciesNotFoundError
from ..services.matching import DryRunMatchingService
from ..services.media import (
    MediaPaths,
    MediaStorageService,
    MediaTooLargeError,
    MediaValidationError,
    UnsupportedMediaTypeError,
    media_url,
)
from ..services.memo_review import MemoReviewConfirmation, MemoReviewConfirmRequest, MemoReviewPreview
from ..services.observation_query import ObservationCursorError, ObservationListQuery, ObservationQueryError
from ..services.observations import (
    ObservationDeleteService,
    ObservationEditService,
    ObservationNotFoundError,
    ObservationReadService,
    ObservationSpeciesNotFoundError,
    ObservationVersionConflictError,
)
from ..services.outings import (
    OutingConflictError,
    OutingCreateRequest,
    OutingDetail,
    OutingListResponse,
    OutingNotFoundError,
    OutingSummary,
    OutingWriteService,
)
from ..services.parse import (
    PhotoPreprocessError,
    PhotoPreprocessService,
    TextSplitError,
    TextSplitService,
)
from ..services.preview import (
    ParseMediaNotFoundError,
    ParsePreviewError,
    ParsePreviewService,
    load_preview_media,
)
from ..services.quick_memo import QuickMemoParser
from ..services.taxonomy import TaxonomyQueryError, TaxonomyService
from ..tools.bird_id import BirdIdTool
from .diagnostics import (
    RECOGNITION_FAILED_MESSAGE,
    ErrorResponse,
    Outcome,
    RequestProblem,
    Stage,
    configure_web_logging,
    install_diagnostics,
    log_event,
    model_failure,
)


class _ParsesPreview(Protocol):
    def parse(self, text: str, media_ids: list[UUID]) -> ParseResult: ...


class _ConfirmsBatch(Protocol):
    def confirm(self, batch: ConfirmedBatch) -> BatchWriteResult: ...


def create_app(
    session_factory: SessionFactory | None = None,
    media_dir: Path | None = None,
    parse_service: _ParsesPreview | None = None,
    batch_service: _ConfirmsBatch | None = None,
    *,
    lifespan: Lifespan[FastAPI] | None = None,
) -> FastAPI:
    """Build an injectable application without opening a database connection."""
    configure_web_logging()
    resolved_session_factory = session_factory or build_session_factory()
    storage = MediaStorageService(
        resolved_session_factory,
        media_dir or config.load_media_dir(),
    )
    storage.paths.root.mkdir(parents=True, exist_ok=True)
    media_responses = StaticFiles()
    active_parse_service: ParsePreviewService | None = None
    parse_service_lock = Lock()
    writer = BatchWriteService(resolved_session_factory)
    active_batch_service = batch_service or writer
    observation_reader = ObservationReadService(resolved_session_factory)
    outing_writer = OutingWriteService(resolved_session_factory)
    observation_editor = ObservationEditService(resolved_session_factory)
    observation_deleter = ObservationDeleteService(resolved_session_factory)
    dialogue_write = DialogueWriteService(
        resolved_session_factory, observation_reader, writer, outing_writer, observation_deleter,
    )
    dialogue_query = DialogueQueryService(_WebModel(json_mode=True), observation_reader, dialogue_write)
    life_list = LifeListService(resolved_session_factory)
    taxonomy = TaxonomyService(resolved_session_factory)
    memo_parser = QuickMemoParser(_WebModel(), taxonomy)
    app = FastAPI(
        title="Vibirding API",
        version="2.0.0",
        lifespan=lifespan,
        responses={code: {"model": ErrorResponse} for code in (422, 500, 503)},
    )
    install_diagnostics(app)

    def get_parse_service() -> ParsePreviewService:
        nonlocal active_parse_service
        with parse_service_lock:
            if active_parse_service is None:
                active_parse_service = _build_parse_service(resolved_session_factory, storage.paths)
            return active_parse_service

    @app.post(
        "/api/media",
        response_model=MediaUploadResponse,
        status_code=status.HTTP_201_CREATED,
        responses={
            status.HTTP_200_OK: {"model": MediaUploadResponse},
            status.HTTP_400_BAD_REQUEST: {"description": "Empty or invalid JPEG"},
            status.HTTP_413_CONTENT_TOO_LARGE: {"description": "File too large"},
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE: {
                "description": "Unsupported media type"
            },
        },
    )
    def upload_media(
        response: Response,
        photo: Annotated[UploadFile, File(description="JPEG bird photo")],
    ) -> MediaUploadResponse:
        try:
            stored = storage.store(
                photo.file,
                photo.filename or "",
                photo.content_type or "",
            )
        except UnsupportedMediaTypeError:
            raise RequestProblem(415, "当前只支持 JPEG 图片，请选择 JPEG 后重试。") from None
        except MediaTooLargeError:
            raise RequestProblem(413, "图片超过 2 MiB，请缩小后重试。") from None
        except MediaValidationError:
            raise RequestProblem(400, "无法读取上传图片，请选择有效的 JPEG 后重试。") from None

        response.status_code = (
            status.HTTP_201_CREATED if stored.created else status.HTTP_200_OK
        )
        return MediaUploadResponse(
            media_id=stored.photo_id,
            hash=stored.content_hash,
            url=media_url(stored.content_hash),
        )

    @app.post(
        "/api/parse",
        response_model=MemoReviewPreview | QuickMemoParseResult | ParseResult,
        responses={
            status.HTTP_404_NOT_FOUND: {"description": "Media not found"},
            status.HTTP_502_BAD_GATEWAY: {
                "description": "Text model or structured response failed",
                "model": ErrorResponse,
            },
        },
    )
    def parse_preview(request: ParseRequest) -> MemoReviewPreview | QuickMemoParseResult | ParseResult:
        started = perf_counter()
        try:
            if request.mode is not None:
                rows = load_preview_media(resolved_session_factory, request.media_ids)
                reference_date = request.reference_date or memo_parser.reference_date()
                try:
                    if request.mode == "quick_memo":
                        return memo_parser.parse(request.text, request.media_ids, reference_date)
                    memo, excerpts, context_sources = memo_parser.parse_with_sources(
                        request.text, request.media_ids, reference_date
                    )
                except TextSplitError:
                    log_event(Stage.MODEL_STRUCTURE, Outcome.MODEL_FAILED, started)
                except RequestProblem as problem:
                    if problem.outcome != Outcome.MODEL_FAILED:
                        raise
                else:
                    return get_parse_service().review_memo(memo, excerpts, context_sources, rows)
                unparsed = memo_parser.unparsed(request.text, request.media_ids, reference_date)
                if request.mode == "quick_memo":
                    return unparsed
                return MemoReviewPreview(
                    **unparsed.model_dump(), mode="memo_review", excerpts={}, context_sources={}, photos=[]
                )
            return (parse_service or get_parse_service()).parse(request.text, request.media_ids)
        except ParseMediaNotFoundError:
            raise RequestProblem(404, "找不到所选照片，请重新上传后再整理。") from None
        except TextSplitError:
            raise model_failure(Stage.MODEL_STRUCTURE, started) from None
        except (DeepSeekError, APIError, TimeoutError) as exc:
            raise _model_call_failure(exc, started) from None
        except (ParsePreviewError, PhotoPreprocessError, ParseAssemblyError):
            raise RequestProblem(400, "整理请求无效，请检查笔记和照片后重试。") from None

    @app.post(
        "/api/observations",
        response_model=BatchWriteResult,
        status_code=status.HTTP_201_CREATED,
        responses={
            status.HTTP_400_BAD_REQUEST: {
                "description": "Batch was not explicitly or unambiguously confirmed"
            },
            status.HTTP_404_NOT_FOUND: {"description": "Media not found"},
            status.HTTP_409_CONFLICT: {
                "description": "Media already belongs to another session or confirmation token payload differs"
            },
        },
    )
    def create_observations(
        request: ObservationCreateRequest,
    ) -> BatchWriteResult:
        batch = ConfirmedBatch(
            raw_text=request.text,
            media_ids=request.media_ids,
            observations=request.observations,
            confirmed=request.confirmed,
            client_token=request.client_token,
        )
        try:
            return active_batch_service.confirm(batch)
        except BatchMediaNotFoundError:
            raise RequestProblem(404, "找不到本批次的照片，请重新上传并整理后确认。") from None
        except BatchMediaConflictError:
            raise RequestProblem(409, "照片已归属其他批次，请调整选择后重试。") from None
        except BatchTokenConflictError:
            raise RequestProblem(409, "确认请求与原批次不一致，请重新检查草稿后确认。") from None
        except BatchConfirmationError:
            raise RequestProblem(400, "批次确认无效，请检查草稿和照片后再确认。") from None

    @app.post(
        "/api/memo-reviews/confirmations",
        response_model=BatchWriteResult,
        status_code=status.HTTP_201_CREATED,
        responses={
            400: {"model": ErrorResponse},
            404: {"model": ErrorResponse},
            409: {"model": ErrorResponse},
        },
    )
    def confirm_memo(request: MemoReviewConfirmRequest) -> BatchWriteResult:
        try:
            return writer.confirm_memo(request)
        except MemoReviewNotFoundError:
            raise RequestProblem(404, "找不到要续办的备忘确认批次。") from None
        except OutingNotFoundError:
            raise RequestProblem(404, "找不到所选经历，请重新选择。") from None
        except BatchMediaNotFoundError:
            raise RequestProblem(404, "找不到本次备忘的照片。") from None
        except BatchTokenConflictError:
            raise RequestProblem(409, "确认请求与原批次不一致，请重新检查草稿后确认。") from None
        except MemoReviewContinuationError:
            raise RequestProblem(409, "该批次已续办或没有失败项，请重新读取确认结果。") from None
        except BatchConfirmationError:
            raise RequestProblem(400, "备忘确认无效，请检查来源与工作稿后再确认。") from None

    @app.get(
        "/api/memo-reviews/confirmations/{client_token}",
        response_model=MemoReviewConfirmation,
        responses={404: {"model": ErrorResponse}},
    )
    def read_memo_confirmation(client_token: UUID) -> MemoReviewConfirmation:
        try:
            return writer.get_memo_confirmation(client_token)
        except MemoReviewNotFoundError:
            raise RequestProblem(404, "找不到已提交的备忘确认批次。") from None

    @app.post(
        "/api/dialogue-query",
        response_model=DialogueResult | DialogueClarification | WriteClarification | WritePreview,
        responses={code: {"model": ErrorResponse} for code in (400, 404, 409, 502)},
    )
    def query_dialogue(
        request: DialogueQuestion | DialogueFollowup | WriteSelection,
    ) -> DialogueResult | DialogueClarification | WriteClarification | WritePreview:
        started = perf_counter()
        try:
            if isinstance(request, WriteSelection):
                return dialogue_write.select(request)
            return dialogue_query.query(request)
        except DialogueWriteModelError as exc:
            problem = model_failure(Stage.MODEL_STRUCTURE, started, dialogue=True)
            raise RequestProblem(502, f"{problem.detail}{exc.field_hint}", problem.outcome) from None
        except DialogueModelOutputError:
            raise model_failure(Stage.MODEL_STRUCTURE, started, dialogue=True) from None
        except ObservationCursorError:
            raise RequestProblem(400, "分页游标无效，请重新提交原问题。") from None
        except DialogueWriteError as exc:
            raise RequestProblem(exc.status_code, str(exc)) from None
        except DialogueQueryError as exc:
            raise RequestProblem(400, str(exc)) from None

    @app.post(
        "/api/dialogue-query/confirm", response_model=WriteConfirmed,
        responses={code: {"model": ErrorResponse} for code in (400, 404, 409)},
    )
    def confirm_dialogue_write(request: WriteConfirmation) -> WriteConfirmed:
        try:
            return dialogue_write.confirm(request)
        except DialogueWriteError as exc:
            raise RequestProblem(exc.status_code, str(exc)) from None

    @app.post(
        "/api/dialogue-query/cancel", response_model=WriteCancelled,
        responses={409: {"model": ErrorResponse}},
    )
    def cancel_dialogue_write(request: WriteToken) -> WriteCancelled:
        try:
            return dialogue_write.cancel(request.preview_token)
        except DialogueWriteError as exc:
            raise RequestProblem(exc.status_code, str(exc)) from None

    @app.post(
        "/api/outings", response_model=OutingSummary, status_code=status.HTTP_201_CREATED,
        responses={409: {"model": ErrorResponse}},
    )
    def create_outing(request: OutingCreateRequest) -> OutingSummary:
        try:
            return outing_writer.create_outing(request)
        except OutingConflictError:
            raise RequestProblem(409, "该经历已使用不同内容创建，请刷新后重试。") from None

    @app.get("/api/outings", response_model=OutingListResponse)
    def list_outings() -> OutingListResponse:
        return observation_reader.list_outings()

    @app.get("/api/outings/{outing_id}", response_model=OutingDetail, responses={404: {"model": ErrorResponse}})
    def get_outing(outing_id: UUID) -> OutingDetail:
        try:
            return observation_reader.get_outing(outing_id)
        except OutingNotFoundError:
            raise RequestProblem(404, "找不到该经历。") from None

    @app.get(
        "/api/observations",
        response_model=ObservationListResponse,
    )
    def list_observations(
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        place: str | None = None,
        species: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        species_id: UUID | None = None,
        cursor: str | None = None,
    ) -> ObservationListResponse:
        try:
            query = ObservationListQuery.for_web(
                limit=limit,
                place=place,
                species=species,
                date_from=date_from,
                date_to=date_to,
                species_id=species_id,
                cursor=cursor,
            )
            return observation_reader.list_observations(query)
        except ObservationCursorError:
            raise RequestProblem(400, "分页游标无效，请从第一页重新查询。") from None
        except ObservationQueryError:
            raise RequestProblem(400, "查询条件无效，请检查日期范围后重试。") from None

    @app.get(
        "/api/observations/{observation_id}",
        response_model=ObservationDetail,
        responses={
            status.HTTP_404_NOT_FOUND: {"description": "Observation not found"}
        },
    )
    def get_observation(observation_id: UUID) -> ObservationDetail:
        try:
            return observation_reader.get_observation(observation_id)
        except ObservationNotFoundError:
            raise RequestProblem(404, "找不到这条记录，请刷新列表后重试。") from None

    @app.patch(
        "/api/observations/{observation_id}",
        response_model=ObservationDetail,
        responses={
            status.HTTP_404_NOT_FOUND: {
                "description": "Observation or species not found"
            },
            status.HTTP_409_CONFLICT: {"description": "Observation version does not match"},
        },
    )
    def update_observation(
        observation_id: UUID,
        request: ObservationUpdateRequest,
    ) -> ObservationDetail:
        try:
            return observation_editor.update_observation(
                observation_id,
                request,
            )
        except ObservationNotFoundError:
            raise RequestProblem(404, "找不到这条记录，请刷新列表后重试。") from None
        except ObservationSpeciesNotFoundError:
            raise RequestProblem(404, "找不到所选物种，请重新选择后重试。") from None
        except ObservationVersionConflictError:
            raise RequestProblem(409, "记录已更新，请刷新") from None

    @app.delete(
        "/api/observations/{observation_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        response_class=Response,
        responses={
            status.HTTP_404_NOT_FOUND: {"description": "Observation not found"}
        },
    )
    def delete_observation(observation_id: UUID) -> Response:
        try:
            observation_deleter.delete_observation(observation_id)
        except ObservationNotFoundError:
            raise RequestProblem(404, "找不到这条记录，请刷新列表后重试。") from None
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.get("/api/life-list", response_model=LifeListResponse)
    def list_life_list() -> LifeListResponse:
        return life_list.list_species()

    @app.post(
        "/api/life-list/review/confirm",
        response_model=LifeListReviewResult,
        responses={status.HTTP_409_CONFLICT: {"description": "Review targets changed"}},
    )
    def confirm_life_list_review(request: LifeListReviewRequest) -> LifeListReviewResult:
        try:
            return life_list.confirm_review(request)
        except LifeListReviewConflictError:
            raise RequestProblem(409, "待复核记录或物种已变化，请刷新清单后重试。") from None

    @app.get(
        "/api/life-list/{species_id}",
        response_model=LifeListSpeciesResponse,
        responses={status.HTTP_404_NOT_FOUND: {"description": "No confirmed observations for this species"}},
    )
    def get_life_list_species(species_id: UUID) -> LifeListSpeciesResponse:
        try:
            return life_list.get_species(species_id)
        except LifeListSpeciesNotFoundError:
            raise RequestProblem(404, "该物种没有已确认观测，返回生涯清单查看其他物种。") from None

    @app.get(
        "/api/species",
        response_model=SpeciesSearchResponse,
    )
    def search_species(
        q: Annotated[str, Query(min_length=1, max_length=100)],
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
    ) -> SpeciesSearchResponse:
        try:
            return taxonomy.search(q, limit)
        except TaxonomyQueryError:
            raise RequestProblem(400, "请输入有效的物种名称后重试。") from None

    @app.api_route("/media/{filename}", methods=["GET", "HEAD"], include_in_schema=False)
    def original_photo(request: Request, filename: str) -> Response:
        path = storage.find_original(filename)
        if path is None:
            raise RequestProblem(404, "找不到该照片，请检查地址。")
        # Keep the existing static-file caching and range response semantics.
        response = media_responses.file_response(path, path.stat(), request.scope)
        if response.status_code == 200:
            response.headers["Content-Type"] = "image/jpeg"
        return response

    return app


def _build_parse_service(session_factory: SessionFactory, media_paths: MediaPaths) -> ParsePreviewService:
    """Compose Web adapters; only a text split requires a model client."""
    taxonomy = TaxonomyService(session_factory)
    matching = DryRunMatchingService(taxonomy)
    return ParsePreviewService(
        session_factory=session_factory,
        text_splitter=_WebTextSplitter(),
        photo_preprocessor=PhotoPreprocessService(_WebBirdIdentifier(BirdIdTool())),
        assembly=ParseAssemblyService(matching),
        media_paths=media_paths,
    )


def _model_call_failure(error: Exception, started: float, *, dialogue: bool = False) -> RequestProblem:
    if isinstance(error, APIResponseValidationError) or isinstance(error.__cause__, APIResponseValidationError):
        return model_failure(Stage.MODEL_STRUCTURE, started, dialogue=dialogue)
    return model_failure(Stage.MODEL_REQUEST, started, dialogue=dialogue)


class _WebModel:
    def __init__(self, *, json_mode: bool = False) -> None:
        self._client: DeepSeekClient | None = None
        self._lock = Lock()
        self._json_mode = json_mode

    def complete(self, messages: list[dict], tools: list[dict] | None = None) -> ModelResponse:
        with self._lock:
            if self._client is None:
                started = perf_counter()
                try:
                    self._client = DeepSeekClient(json_mode=True) if self._json_mode else DeepSeekClient()
                except Exception:
                    raise model_failure(Stage.MODEL_INIT, started, dialogue=self._json_mode) from None
                log_event(Stage.MODEL_INIT, Outcome.MODEL_OK, started)
            client = self._client
        started = perf_counter()
        try:
            return client.complete(messages, tools=tools)
        except (ValueError, IndexError, AttributeError, TypeError):
            raise model_failure(Stage.MODEL_STRUCTURE, started, dialogue=self._json_mode) from None
        except Exception as exc:
            raise _model_call_failure(exc, started, dialogue=self._json_mode) from None


class _WebTextSplitter:
    def __init__(self) -> None:
        self._splitter = TextSplitService(_WebModel())

    def split(self, text: str) -> list[DraftObservation]:
        started = perf_counter()
        try:
            return self._splitter.split(text)
        except (ValueError, IndexError, AttributeError, TypeError):
            # Payload conversion and text split validation both run inside split().
            raise model_failure(Stage.MODEL_STRUCTURE, started) from None


class _WebBirdIdentifier:
    def __init__(self, provider: BirdIdTool) -> None:
        self._provider = provider

    def identify(self, image_path: str) -> BirdIdResult:
        started = perf_counter()
        try:
            result = self._provider.identify(image_path)
        except Exception:
            result = BirdIdResult(status="failed")
        if result.status == "failed":
            log_event(Stage.RECOGNITION, Outcome.RECOGNITION_FAILED, started)
            return BirdIdResult(status="failed", message=RECOGNITION_FAILED_MESSAGE)
        outcome = (
            Outcome.IDENTIFIED
            if result.status == "identified" and result.targets and result.targets[0]
            else Outcome.UNRECOGNIZED
        )
        # The provider uses fixed messages for a successful search with no candidate.
        log_event(Stage.RECOGNITION, outcome, started)
        return result
