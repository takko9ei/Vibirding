"""Observation read models and transaction-scoped management operations."""

from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager, nullcontext
from typing import Iterator
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..db.models import ObservationRow, PhotoRow, SessionRow
from ..db.repository import (
    ObservationRepository,
    OutingRepository,
    PhotoRepository,
    SessionRepository,
    SpeciesRepository,
)
from ..db.session import SessionFactory
from ..schemas import (
    ObservationDetail,
    ObservationListResponse,
    ObservationPhoto,
    ObservationSessionInfo,
    ObservationSummary,
    ObservationUpdateRequest,
)
from .media import media_url
from .observation_query import ObservationCursor, ObservationFilters, ObservationListQuery, observation_date_issue
from .outings import (
    OutingDetail,
    OutingListResponse,
    OutingMemo,
    OutingNotFoundError,
    OutingObservation,
    OutingSession,
    OutingSpecies,
    OutingSummary,
)


class ObservationNotFoundError(LookupError):
    """The requested observation UUID does not exist."""


class ObservationSpeciesNotFoundError(LookupError):
    """An edit references a taxonomy UUID that does not exist."""


class ObservationVersionConflictError(ValueError):
    """The observation changed since the client loaded it."""


class ObservationReadService:
    """Build safe public observation views without database side effects."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    @contextmanager
    def read_snapshot(self) -> Iterator[Session]:
        with self._session_factory() as session:
            session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            yield session

    def list_observations(
        self,
        query: ObservationListQuery,
        *,
        session: Session | None = None,
    ) -> ObservationListResponse:
        context = self._session_factory() if session is None else nullcontext(session)
        with context as db:
            rows = ObservationRepository(db).list_recent(
                query.filters,
                limit=query.page.limit + 1,
                before_sequence_no=query.cursor.sequence_no if query.cursor else None,
            )
            has_more = len(rows) > query.page.limit
            rows = rows[:query.page.limit]
            next_cursor = (
                ObservationCursor(rows[-1].sequence_no, query.filters.digest()).encode()
                if has_more else None
            )
            photos = PhotoRepository(db).list_for_observations([row.id for row in rows])
            photos_by_observation = self._group_photos(photos)
            items = [self._to_summary(row, photos_by_observation.get(row.id, [])) for row in rows]
        return ObservationListResponse(items=items, next_cursor=next_cursor, has_more=has_more)

    def count_observations(self, filters: ObservationFilters, *, distinct_species: bool, session: Session) -> int:
        return ObservationRepository(session).count_matches(filters, distinct_species=distinct_species)

    def list_outings(self) -> OutingListResponse:
        with self._session_factory() as session:
            return OutingListResponse(items=[
                OutingSummary.from_row(row) for row in OutingRepository(session).list_outings()
            ])

    def get_outing(self, outing_id: UUID) -> OutingDetail:
        with self.read_snapshot() as session:
            outing = OutingRepository(session).get_by_id(outing_id)
            if outing is None:
                raise OutingNotFoundError

            batches = SessionRepository(session).list_for_outing(outing_id)
            photos = PhotoRepository(session)
            batch_photos = defaultdict(list)
            for photo in photos.list_for_sessions([batch.id for batch in batches]):
                batch_photos[photo.session_id].append(self._to_photo(photo))
            memo_batches = defaultdict(list)
            for batch in batches:
                memo_batches[batch.outing_memo_id].append(OutingSession(
                    session_id=batch.id, created_at=batch.created_at, status=batch.status,
                    photos=batch_photos[batch.id],
                ))
            memos = [
                OutingMemo(memo_id=batch.id, raw_text=batch.raw_text, sessions=memo_batches[batch.id])
                for batch in batches if batch.id == batch.outing_memo_id
            ]

            rows = ObservationRepository(session).list_with_catalog(outing_id=outing_id)
            observation_photos = self._group_photos(photos.list_for_observations([row.id for row, _, _ in rows]))
            observations = [
                OutingObservation(
                    **self._to_summary(row, observation_photos.get(row.id, [])).model_dump(),
                    session_id=row.session_id, date_issue=observation_date_issue(row.obs_date),
                )
                for row, _, _ in rows
            ]
            species_names = {
                species.id: species.canonical_chinese_name
                for _, species, member in rows if member and species is not None
            }
            species = [
                OutingSpecies(species_id=species_id, canonical_chinese_name=name)
                for species_id, name in sorted(species_names.items(), key=lambda item: (item[1], item[0]))
            ]
            return OutingDetail(
                **OutingSummary.from_row(outing).model_dump(), memos=memos, observations=observations, species=species,
            )

    def get_observation(self, observation_id: UUID) -> ObservationDetail:
        with self._session_factory() as session:
            observation_repository = ObservationRepository(session)
            row = observation_repository.get_by_id(observation_id)
            if row is None:
                raise ObservationNotFoundError(
                    f"observation not found: {observation_id}"
                )
            return _detail_for_row(session, row)

    @staticmethod
    def _group_photos(
        photos: list[PhotoRow],
    ) -> dict[UUID, list[PhotoRow]]:
        grouped: dict[UUID, list[PhotoRow]] = defaultdict(list)
        for photo in photos:
            if photo.observation_id is not None:
                grouped[photo.observation_id].append(photo)
        return grouped

    @staticmethod
    def _to_summary(
        row: ObservationRow,
        photos: list[PhotoRow],
    ) -> ObservationSummary:
        return ObservationSummary(
            observation_id=row.id,
            timestamp=row.timestamp,
            species_label=row.species,
            species_id=row.species_id,
            count=row.count,
            place=row.place,
            obs_date=row.obs_date,
            time_of_day=row.time_of_day,
            photo_count=len(photos),
            thumbnail_url=media_url(photos[0].content_hash) if photos else None,
        )

    @classmethod
    def _to_detail(
        cls,
        row: ObservationRow,
        photos: list[PhotoRow],
        session_row: SessionRow | None,
    ) -> ObservationDetail:
        summary = cls._to_summary(row, photos)
        return ObservationDetail(
            **summary.model_dump(),
            version=row.version,
            behavior=row.behavior,
            raw_note=row.raw_note,
            confidence=row.confidence,
            source=row.source,
            flags=list(row.flags),
            photos=[cls._to_photo(photo) for photo in photos],
            session=cls._to_session(session_row) if session_row else None,
        )

    @staticmethod
    def _to_photo(row: PhotoRow) -> ObservationPhoto:
        return ObservationPhoto(
            media_id=row.id,
            url=media_url(row.content_hash),
            original_filename=row.original_filename,
            mime_type=row.mime_type,
            size_bytes=row.size_bytes,
        )

    @staticmethod
    def _to_session(row: SessionRow) -> ObservationSessionInfo:
        return ObservationSessionInfo(
            session_id=row.id,
            created_at=row.created_at,
            raw_text=row.raw_text,
            status=row.status,
        )


class ObservationEditService:
    """Apply one atomic management edit without changing audit relations."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    def update_observation(
        self,
        observation_id: UUID,
        request: ObservationUpdateRequest,
    ) -> ObservationDetail:
        with self._session_factory.begin() as session:
            row, changes = self.plan_update(session, observation_id, request, lock=True)
            self.apply_update(session, row, changes)
            return _detail_for_row(session, row)

    @classmethod
    def plan_update(
        cls, session: Session, observation_id: UUID, request: ObservationUpdateRequest, *, lock: bool = False,
    ) -> tuple[ObservationRow, dict]:
        repository = ObservationRepository(session)
        row = repository.get_for_update(observation_id) if lock else repository.get_by_id(observation_id)
        if row is None:
            raise ObservationNotFoundError(f"observation not found: {observation_id}")
        if row.version != request.version:
            raise ObservationVersionConflictError("记录已更新，请刷新")

        changes = request.model_dump(exclude_unset=True, exclude={"version"})
        cls._resolve_species_changes(session, row, changes, lock=lock)
        if "obs_date" in changes and changes["obs_date"] is not None:
            changes["obs_date"] = changes["obs_date"].isoformat()
        if "species_label" in changes:
            changes["species"] = changes.pop("species_label")
        return row, changes

    @staticmethod
    def apply_update(session: Session, row: ObservationRow, changes: dict) -> None:
        ObservationRepository(session).update_fields(row, {**changes, "version": row.version + 1})

    @staticmethod
    def _resolve_species_changes(session: Session, row: ObservationRow, changes: dict, *, lock: bool) -> None:
        label_sent = "species_label" in changes
        species_id_sent = "species_id" in changes

        if label_sent and not species_id_sent:
            changes["species_id"] = None

        if "species_id" not in changes:
            return
        species_id = changes["species_id"]
        if species_id is None:
            changes.update(identity_status="unmapped", unresolved_species_id=None)
            return

        species_row = SpeciesRepository(session).get_by_id(species_id, lock=lock)
        if species_row is None:
            raise ObservationSpeciesNotFoundError(
                f"species not found: {species_id}"
            )
        changes["species_label"] = species_row.canonical_chinese_name
        if species_id != row.species_id:
            changes.update(identity_status="pending_review", unresolved_species_id=None)


class ObservationDeleteService:
    """Delete one observation while preserving its audit and media records."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    def delete_observation(self, observation_id: UUID, *, session: Session | None = None) -> None:
        with self._session_factory.begin() if session is None else nullcontext(session) as db:
            repository = ObservationRepository(db)
            row = repository.get_for_update(observation_id)
            if row is None:
                raise ObservationNotFoundError(f"observation not found: {observation_id}")
            repository.delete(row)


def _detail_for_row(session, row: ObservationRow) -> ObservationDetail:
    """Load immutable relations and reuse the 3.4 public detail mapping."""
    photos = PhotoRepository(session).list_for_observations([row.id])
    session_row = (
        SessionRepository(session).get_by_id(row.session_id)
        if row.session_id is not None
        else None
    )
    return ObservationReadService._to_detail(row, photos, session_row)
