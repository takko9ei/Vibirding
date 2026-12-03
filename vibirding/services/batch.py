"""Explicitly confirmed, partially successful batch observation persistence."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from contextlib import nullcontext
from datetime import datetime, timezone
from hashlib import sha256

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db.models import PhotoRow, SessionRow
from ..db.repository import (
    ObservationRepository,
    OutingRepository,
    PhotoRepository,
    SessionRepository,
)
from ..db.session import SessionFactory
from ..schemas import (
    BatchWriteResult,
    ConfirmedBatch,
    CreatedObservation,
    DraftObservation,
    FailedObservation,
)
from .media import media_url
from .memo_review import (
    MemoReviewConfirmation,
    MemoReviewConfirmRequest,
    MemoReviewSource,
    MemoReviewState,
)
from .outings import OutingNotFoundError


class BatchConfirmationError(ValueError):
    """The request does not represent an explicit, unambiguous confirmation."""


class BatchMediaError(ValueError):
    """The confirmed batch refers to invalid or already-owned media."""


class BatchMediaNotFoundError(BatchMediaError):
    """One or more confirmed media IDs do not exist."""


class BatchMediaConflictError(BatchMediaError):
    """One or more media objects already belong to another session."""


class BatchTokenConflictError(ValueError):
    """The confirmation token already belongs to a different payload."""


class MemoReviewNotFoundError(ValueError):
    """The token does not identify a committed memo confirmation."""


class MemoReviewContinuationError(ValueError):
    """The previous confirmation has already been continued or has no failures."""


class _BatchItemError(ValueError):
    """One draft cannot be persisted, but sibling drafts may continue."""


class BatchWriteService:
    """Persist a confirmed session with savepoint-isolated observation writes."""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        id_factory: Callable[[], uuid.UUID] = uuid.uuid4,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._id_factory = id_factory
        self._now = now or (lambda: datetime.now(timezone.utc))

    def confirm(self, batch: ConfirmedBatch, *, session: Session | None = None) -> BatchWriteResult:
        self._validate_confirmation(batch)

        confirmation_hash = None
        if batch.client_token is not None:
            payload = batch.model_dump(mode="json", exclude={"client_token"})
            confirmation_hash = self._hash(payload)

        with self._session_factory.begin() if session is None else nullcontext(session) as db:
            session_repository = SessionRepository(db)
            session_row, new_session = self._claim_session(
                session_repository,
                raw_text=batch.raw_text,
                user_id=batch.user_id,
                client_token=batch.client_token,
                confirmation_hash=confirmation_hash,
            )
            if not new_session:
                return BatchWriteResult.model_validate(session_row.confirmation_result)

            photo_repository = PhotoRepository(db)
            photos_by_id = photo_repository.lock_many(batch.media_ids)
            self._validate_media(batch.media_ids, photos_by_id)
            photo_repository.assign_session(
                [photos_by_id[photo_id] for photo_id in batch.media_ids],
                session_row.id,
            )
            result = self._write_drafts(db, batch, session_row.id, photos_by_id)
            session_repository.finish(session_row, self._status(result), result)
            return result

    def confirm_memo(self, request: MemoReviewConfirmRequest) -> BatchWriteResult:
        if request.confirmed is not True:
            raise BatchConfirmationError("memo must be explicitly confirmed")
        # The original C4 payload must still match tokens committed before C5.
        excluded = {"client_token"}
        if request.outing_id is None:
            excluded.add("outing_id")
        confirmation_hash = self._hash({"memo_review": request.model_dump(mode="json", exclude=excluded)})

        with self._session_factory.begin() as session:
            repository = SessionRepository(session)
            # Check existing tokens before interpreting a new request's source or parent.
            existing = repository.get_by_token(request.client_token)
            if existing is not None:
                self._check_token(existing, confirmation_hash)
                return self._memo_state(existing).result

            if request.previous_token is not None:
                previous_row = repository.get_by_token(request.previous_token, lock=True)
                previous = self._memo_state(previous_row)
                raw_text, source = previous_row.raw_text, previous.source
                expected_ids = {item.client_draft_id for item in previous.result.failed}
            else:
                previous_row, previous = None, None
                preview = request.preview
                if preview is None or not preview.validate_sources():
                    raise BatchConfirmationError("memo source preview is invalid")
                raw_text = preview.raw_text
                source = MemoReviewSource.model_validate(preview.model_dump(exclude={"raw_text"}))
                expected_ids = {draft.client_draft_id for draft in source.draft_observations}

            row, new_session = self._claim_session(
                repository,
                raw_text=raw_text,
                user_id=None,
                client_token=request.client_token,
                confirmation_hash=confirmation_hash,
            )
            if not new_session:
                return self._memo_state(row).result
            if previous is not None and (previous.continued_by is not None or not expected_ids):
                raise MemoReviewContinuationError("confirmation is no longer resumable")

            draft_ids = [draft.client_draft_id for draft in request.observations]
            if set(draft_ids) != expected_ids or len(draft_ids) != len(expected_ids):
                raise BatchConfirmationError("memo working drafts must match the source")

            batch = ConfirmedBatch(
                raw_text=raw_text,
                media_ids=source.media_ids,
                observations=request.observations,
                confirmed=True,
                client_token=request.client_token,
            )
            self._validate_confirmation(batch)
            photos = PhotoRepository(session).lock_many(source.media_ids)
            if len(photos) != len(source.media_ids):
                raise BatchMediaNotFoundError("memo media is missing")
            for photo in source.photos:
                stored = photos[photo.photo_id]
                if photo.url != media_url(stored.content_hash) or photo.original_filename != stored.original_filename:
                    raise BatchConfirmationError("memo photo source is invalid")

            if previous_row is not None:
                row.outing_memo_id = previous_row.outing_memo_id
            elif request.outing_id is not None:
                outings = OutingRepository(session)
                if outings.get_by_id(request.outing_id, lock=True) is None:
                    raise OutingNotFoundError
                outings.add_memo(request.outing_id, row)

            result = self._write_drafts(session, batch, row.id, photos, claim_photos=True)
            state = MemoReviewState(
                source=source,
                observations=batch.observations,
                result=result,
                available_media_ids=[media_id for media_id in source.media_ids if photos[media_id].session_id is None],
                previous_token=request.previous_token,
            )
            if previous is not None:
                previous.continued_by = request.client_token
                repository.finish(previous_row, previous_row.status, previous)
            repository.finish(row, self._status(result), state)
            return result

    def get_memo_confirmation(self, token: uuid.UUID) -> MemoReviewConfirmation:
        with self._session_factory() as session:
            row = SessionRepository(session).get_by_token(token)
            state = self._memo_state(row)
            return MemoReviewConfirmation(
                **state.model_dump(), client_token=token, raw_text=row.raw_text, status=row.status,
            )

    @staticmethod
    def _memo_state(row: SessionRow | None) -> MemoReviewState:
        snapshot = row.confirmation_result if row is not None else None
        if snapshot is None or "source" not in snapshot:
            raise MemoReviewNotFoundError("memo confirmation does not exist")
        return MemoReviewState.model_validate(snapshot)

    @staticmethod
    def _hash(payload: dict) -> str:
        return sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

    @staticmethod
    def _check_token(row: SessionRow, confirmation_hash: str | None) -> None:
        if row.confirmation_hash != confirmation_hash:
            raise BatchTokenConflictError("client_token was already used for a different confirmation")

    def _claim_session(
        self,
        repository: SessionRepository,
        *,
        raw_text: str,
        user_id: uuid.UUID | None,
        client_token: uuid.UUID | None,
        confirmation_hash: str | None,
    ) -> tuple[SessionRow, bool]:
        row, created = repository.create_or_get(
            session_id=self._id_factory(),
            created_at=self._now(),
            raw_text=raw_text,
            user_id=user_id,
            client_token=client_token,
            confirmation_hash=confirmation_hash,
        )
        if not created:
            self._check_token(row, confirmation_hash)
        return row, created

    def _write_drafts(
        self,
        session: Session,
        batch: ConfirmedBatch,
        session_id: uuid.UUID,
        photos_by_id: dict[uuid.UUID, PhotoRow],
        *,
        claim_photos: bool = False,
    ) -> BatchWriteResult:
        created: list[CreatedObservation] = []
        failed: list[FailedObservation] = []
        for draft in batch.observations:
            try:
                observation_id = self._write_draft(
                    session, draft, batch, photos_by_id, session_id, claim_photos=claim_photos,
                )
            except _BatchItemError as exc:
                failed.append(FailedObservation(client_draft_id=draft.client_draft_id, reason=str(exc)))
            except IntegrityError:
                failed.append(FailedObservation(
                    client_draft_id=draft.client_draft_id, reason="数据库约束拒绝了这条观测。",
                ))
            else:
                created.append(CreatedObservation(
                    client_draft_id=draft.client_draft_id, observation_id=observation_id,
                ))
        return BatchWriteResult(session_id=session_id, created=created, failed=failed)

    @staticmethod
    def _validate_confirmation(batch: ConfirmedBatch) -> None:
        if batch.confirmed is not True:
            raise BatchConfirmationError("batch must be explicitly confirmed")
        if len(set(batch.media_ids)) != len(batch.media_ids):
            raise BatchConfirmationError("media_ids must be unique within a batch")
        draft_ids = [draft.client_draft_id for draft in batch.observations]
        if len(set(draft_ids)) != len(draft_ids):
            raise BatchConfirmationError(
                "client_draft_id values must be unique within a batch"
            )

    @staticmethod
    def _validate_media(
        requested_ids: list[uuid.UUID],
        photos_by_id: dict[uuid.UUID, PhotoRow],
    ) -> None:
        missing = [photo_id for photo_id in requested_ids if photo_id not in photos_by_id]
        if missing:
            raise BatchMediaNotFoundError(
                f"unknown media_ids: {', '.join(map(str, missing))}"
            )
        owned = [
            photo_id
            for photo_id in requested_ids
            if photos_by_id[photo_id].session_id is not None
        ]
        if owned:
            raise BatchMediaConflictError(
                f"media_ids already belong to a session: {', '.join(map(str, owned))}"
            )

    def _write_draft(
        self,
        session: Session,
        draft: DraftObservation,
        batch: ConfirmedBatch,
        photos_by_id: dict[uuid.UUID, PhotoRow],
        session_id: uuid.UUID,
        *,
        claim_photos: bool,
    ) -> uuid.UUID:
        observation_id = self._id_factory()
        with session.begin_nested():
            if claim_photos and draft.count is not None and not -(2**31) <= draft.count < 2**31:
                raise _BatchItemError("数量超出可保存范围，请核对。")
            photo_rows = self._validate_draft(
                draft, batch.media_ids, photos_by_id
            )
            if claim_photos and any(row.session_id is not None for row in photo_rows):
                raise _BatchItemError("照片已归属其他确认批次。")
            ObservationRepository(session).append_draft(
                draft,
                observation_id=observation_id,
                timestamp=self._now(),
                session_id=session_id,
                user_id=batch.user_id,
            )
            photos = PhotoRepository(session)
            if claim_photos:
                photos.assign_session(photo_rows, session_id)
            photos.assign_observation(photo_rows, observation_id)
        return observation_id

    @staticmethod
    def _validate_draft(
        draft: DraftObservation,
        media_ids: list[uuid.UUID],
        photos_by_id: dict[uuid.UUID, PhotoRow],
    ) -> list[PhotoRow]:
        if len(set(draft.photo_ids)) != len(draft.photo_ids):
            raise _BatchItemError("草稿内含重复照片 ID。")
        outside = [photo_id for photo_id in draft.photo_ids if photo_id not in media_ids]
        if outside:
            raise _BatchItemError("草稿引用了本批次之外的照片。")

        rows = [photos_by_id[photo_id] for photo_id in draft.photo_ids]
        if any(row.observation_id is not None for row in rows):
            raise _BatchItemError("照片已被本批次中更早成功的草稿认领。")
        return rows

    @staticmethod
    def _status(result: BatchWriteResult) -> str:
        if result.created and result.failed:
            return "partial"
        if result.created:
            return "completed"
        return "failed"
