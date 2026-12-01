"""Read-only orchestration for the complete v2 parse preview pipeline."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from ..db.models import PhotoRow
from ..db.repository import PhotoRepository
from ..db.session import SessionFactory
from ..schemas import DraftObservation, ParseResult, PhotoIdentification, PhotoInput, QuickMemoParseResult
from .assembly import ParseAssemblyService
from .media import MediaPaths, media_url
from .memo_review import ContextField, MemoReviewPhoto, MemoReviewPreview, MemoSourceSpan
from .parse import PhotoPreprocessService


class _SplitsText(Protocol):
    def split(self, text: str) -> list[DraftObservation]: ...


class ParsePreviewError(ValueError):
    """The requested preview batch is not valid."""


class ParseMediaNotFoundError(ParsePreviewError):
    """One or more requested media IDs do not exist."""

    def __init__(self, media_ids: list[UUID]) -> None:
        self.media_ids = list(media_ids)
        shown = ", ".join(str(media_id) for media_id in media_ids)
        super().__init__(f"找不到以下媒体：{shown}")


def load_preview_media(
    session_factory: SessionFactory, media_ids: list[UUID]
) -> list[PhotoRow]:
    """Validate and return media in request order for both preview modes."""
    if not media_ids:
        return []
    with session_factory() as session:
        rows_by_id = PhotoRepository(session).get_many(media_ids)
        missing = [media_id for media_id in media_ids if media_id not in rows_by_id]
        if missing:
            raise ParseMediaNotFoundError(missing)
        return [rows_by_id[media_id] for media_id in media_ids]


class ParsePreviewService:
    """Compose text splitting, photo ID, taxonomy matching, and assembly."""

    def __init__(
        self,
        session_factory: SessionFactory,
        text_splitter: _SplitsText,
        photo_preprocessor: PhotoPreprocessService,
        assembly: ParseAssemblyService,
        *,
        media_paths: MediaPaths,
    ) -> None:
        self._session_factory = session_factory
        self._text_splitter = text_splitter
        self._photo_preprocessor = photo_preprocessor
        self._assembly = assembly
        self._media_paths = media_paths

    def parse(self, text: str, media_ids: list[UUID]) -> ParseResult:
        """Build a preview while preserving media order and database state."""
        clean_text = text.strip()
        if not clean_text and not media_ids:
            raise ParsePreviewError("text and media_ids cannot both be empty")
        if len(set(media_ids)) != len(media_ids):
            raise ParsePreviewError("media_ids must be unique within a request")

        rows = load_preview_media(self._session_factory, media_ids)
        drafts = self._text_splitter.split(clean_text) if clean_text else []
        return self._assembly.assemble(drafts, self._identify_photos(rows))

    def review_memo(
        self,
        memo: QuickMemoParseResult,
        excerpts: dict[str, MemoSourceSpan],
        context_sources: dict[ContextField, MemoSourceSpan],
        rows: list[PhotoRow],
    ) -> MemoReviewPreview:
        identified = self._identify_photos(rows)
        assembled, plan = self._assembly.assemble_with_plan(memo.draft_observations, identified)
        assignments = {
            photo_id: draft.client_draft_id
            for draft in assembled.draft_observations
            for photo_id in draft.photo_ids
        }
        photos = []
        for row, photo, match in zip(rows, identified, plan.photos, strict=True):
            candidate = photo.candidate
            photos.append(MemoReviewPhoto(
                photo_id=row.id,
                url=media_url(row.content_hash),
                original_filename=row.original_filename,
                species_label=candidate.species_label if candidate else None,
                confidence=candidate.confidence if candidate else None,
                status=match.status,
                client_draft_id=assignments.get(row.id),
                warning=match.warning,
            ))
        return MemoReviewPreview(
            **assembled.model_dump(exclude={"warnings"}),
            mode="memo_review", memo_status=memo.memo_status, raw_text=memo.raw_text,
            trip=memo.trip, media_ids=memo.media_ids, excerpts=excerpts,
            context_sources=context_sources, photos=photos,
            warnings=[*memo.warnings, *assembled.warnings],
        )

    def _identify_photos(self, rows: list[PhotoRow]) -> list[PhotoIdentification]:
        photo_inputs = []
        for row in rows:
            path = self._media_paths.locate(row.content_hash, row.storage_path, row.size_bytes)
            if path is not None:
                photo_inputs.append(PhotoInput(photo_id=row.id, image_path=str(path)))
        recognized = {
            result.photo_id: result for result in self._photo_preprocessor.preprocess(photo_inputs)
        }
        return [
            recognized.get(row.id) or PhotoIdentification(
                photo_id=row.id, status="failed", warning="媒体文件不存在。",
            )
            for row in rows
        ]
