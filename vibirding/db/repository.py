"""Data-access semantics for observations."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Sequence

from pydantic import BaseModel
from sqlalchemy import Select, case, delete, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ..schemas import (
    QUICK_MEMO_PENDING_REVIEW,
    DraftObservation,
    Observation,
    PhotoMetadataInput,
    SpeciesCatalogEntry,
    SpeciesRecord,
)
from ..services.observation_query import ObservationFilters
from .models import ObservationRow, OutingMemoRow, OutingRow, PhotoRow, SessionRow, SpeciesRow


class ObservationRepository:
    """Persist and query observations without owning transaction boundaries."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def append(self, obs: Observation) -> None:
        """Stage one observation insert in the caller's transaction."""
        self._session.add(
            ObservationRow(
                id=uuid.UUID(obs.id),
                timestamp=_parse_timestamp(obs.timestamp),
                place=obs.place,
                obs_date=obs.obs_date,
                time_of_day=obs.time_of_day,
                species=obs.species,
                count=obs.count,
                behavior=obs.behavior,
                raw_note=obs.raw_note,
                confidence=obs.confidence,
                source=obs.source,
                flags=list(obs.flags),
            )
        )
        self._session.flush()

    def list_with_catalog(
        self, species_id: uuid.UUID | None = None, *, outing_id: uuid.UUID | None = None,
    ) -> list[tuple[ObservationRow, SpeciesRow | None, bool]]:
        """Read membership and catalog names in the same database snapshot."""
        member = (ObservationRow.identity_status == "confirmed") & SpeciesRow.id.is_not(None)
        statement = (
            select(ObservationRow, SpeciesRow, member)
            .outerjoin(SpeciesRow, ObservationRow.species_id == SpeciesRow.id)
            .where(*_observation_predicates(ObservationFilters(species_id=species_id)))
            .order_by(ObservationRow.sequence_no.desc())
        )
        if species_id is not None:
            statement = statement.where(member)
        if outing_id is not None:
            session_ids = _outing_sessions(outing_id).with_only_columns(SessionRow.id)
            statement = statement.where(ObservationRow.session_id.in_(session_ids))
        return [(row, species, included) for row, species, included in self._session.execute(statement)]

    def identity_backfill_rows(self, *, lock: bool) -> list[tuple[ObservationRow, SpeciesRow]]:
        """Find pending identities with both a confirmation batch and a catalog entry."""
        statement = (
            select(ObservationRow, SpeciesRow)
            .join(SpeciesRow, ObservationRow.species_id == SpeciesRow.id)
            .where(ObservationRow.identity_status == "pending_review", ObservationRow.session_id.is_not(None))
            .order_by(ObservationRow.id)
        )
        if lock:
            statement = statement.with_for_update(of=ObservationRow)
        return [(row, species) for row, species in self._session.execute(statement)]

    def lock_many(self, observation_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, ObservationRow]:
        rows = self._session.scalars(
            select(ObservationRow).where(ObservationRow.id.in_(observation_ids))
            .order_by(ObservationRow.id).with_for_update()
        )
        return {row.id: row for row in rows}

    def confirm_identities(self, rows: Sequence[ObservationRow]) -> None:
        """Stage identity changes and their version bumps on validated, locked rows."""
        for row in rows:
            row.identity_status = "confirmed"
            row.version += 1
        self._session.flush()

    def query(
        self,
        filters: ObservationFilters,
    ) -> list[Observation]:
        """Return matching observations in stable insertion order."""
        statement = _observation_statement(filters)
        rows = self._session.scalars(statement.order_by(ObservationRow.sequence_no)).all()
        return [_to_observation(row) for row in rows]

    def list_recent(
        self,
        filters: ObservationFilters,
        *,
        limit: int,
        before_sequence_no: int | None = None,
    ) -> list[ObservationRow]:
        """Return the bounded management list without changing legacy order."""
        statement = _observation_statement(filters)
        if before_sequence_no is not None:
            statement = statement.where(ObservationRow.sequence_no < before_sequence_no)
        return list(
            self._session.scalars(
                statement.order_by(ObservationRow.sequence_no.desc()).limit(limit)
            ).all()
        )

    def list_places(self) -> list[str]:
        statement = select(ObservationRow.place).where(ObservationRow.place.is_not(None)).distinct()
        return list(self._session.scalars(statement))

    def count_matches(self, filters: ObservationFilters, *, distinct_species: bool) -> int:
        count = func.count(ObservationRow.species_id.distinct()) if distinct_species else func.count()
        statement = select(count).select_from(ObservationRow).where(*_observation_predicates(filters))
        return self._session.execute(statement).scalar_one()

    def get_by_id(self, observation_id: uuid.UUID) -> ObservationRow | None:
        """Read one observation by its public UUID."""
        return self._session.get(ObservationRow, observation_id)

    def get_for_update(
        self, observation_id: uuid.UUID
    ) -> ObservationRow | None:
        """Lock one observation until the caller's transaction finishes."""
        return self._session.scalar(
            select(ObservationRow)
            .where(ObservationRow.id == observation_id)
            .with_for_update()
        )

    def update_fields(
        self,
        row: ObservationRow,
        changes: dict[str, Any],
    ) -> None:
        """Stage an already validated set of editable database fields."""
        for field_name, value in changes.items():
            setattr(row, field_name, value)
        self._session.flush()

    def delete(self, row: ObservationRow) -> None:
        """Delete one row; database foreign keys detach linked photos."""
        self._session.delete(row)
        self._session.flush()

    def append_draft(
        self,
        draft: DraftObservation,
        *,
        observation_id: uuid.UUID,
        timestamp: datetime,
        session_id: uuid.UUID,
        user_id: uuid.UUID | None,
    ) -> None:
        """Stage one confirmed v2 draft in the caller's transaction/savepoint."""
        species_id = draft.species_id
        identity_status = "unmapped"
        unresolved_species_id = None
        if species_id is not None:
            catalog_id = SpeciesRepository(self._session).lock_key(species_id)
            identity_status = "confirmed" if catalog_id is not None else "pending_review"
            if catalog_id is None:
                unresolved_species_id, species_id = species_id, None
        elif draft.species_label and draft.species_label.strip() and QUICK_MEMO_PENDING_REVIEW in draft.flags:
            identity_status = "pending_review"

        self._session.add(
            ObservationRow(
                id=observation_id,
                timestamp=timestamp,
                place=draft.place,
                obs_date=draft.obs_date,
                time_of_day=draft.time_of_day,
                species=draft.species_label,
                species_id=species_id,
                identity_status=identity_status,
                unresolved_species_id=unresolved_species_id,
                session_id=session_id,
                count=draft.count,
                behavior=draft.behavior,
                raw_note=draft.raw_note,
                confidence=draft.confidence,
                source=draft.source,
                flags=list(draft.flags),
                user_id=user_id,
            )
        )
        self._session.flush()


class SpeciesRepository:
    """Read and idempotently update the provider-backed species catalog."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def upsert_many(
        self,
        entries: list[SpeciesCatalogEntry],
        batch_size: int = 500,
    ) -> list[SpeciesRecord]:
        """Bulk upsert catalog rows while preserving IDs on provider updates."""
        records_by_key: dict[tuple[str, str], SpeciesRecord] = {}
        for start in range(0, len(entries), batch_size):
            batch = entries[start : start + batch_size]
            values = [
                {
                    "id": uuid.uuid4(),
                    "taxonomy_source": entry.taxonomy_source,
                    "taxonomy_key": entry.taxonomy_key,
                    "canonical_chinese_name": entry.canonical_chinese_name,
                    "scientific_name": entry.scientific_name,
                    "aliases": list(entry.aliases),
                }
                for entry in batch
            ]
            statement = insert(SpeciesRow).values(values)
            statement = statement.on_conflict_do_update(
                constraint="uq_species_source_key",
                set_={
                    "canonical_chinese_name": statement.excluded.canonical_chinese_name,
                    "scientific_name": statement.excluded.scientific_name,
                    "aliases": statement.excluded.aliases,
                },
            ).returning(SpeciesRow)
            rows = self._session.scalars(statement).all()
            for row in rows:
                record = _to_species(row)
                records_by_key[
                    (record.taxonomy_source, record.taxonomy_key)
                ] = record

        return [
            records_by_key[(entry.taxonomy_source, entry.taxonomy_key)]
            for entry in entries
        ]

    def list_all(self) -> list[SpeciesRecord]:
        rows = self._session.scalars(
            select(SpeciesRow).order_by(
                SpeciesRow.taxonomy_source, SpeciesRow.taxonomy_key
            )
        ).all()
        return [_to_species(row) for row in rows]

    def get_by_id(self, species_id: uuid.UUID, *, lock: bool = False) -> SpeciesRow | None:
        """Read one taxonomy row by its stable internal UUID."""
        if lock:
            return self._session.scalar(select(SpeciesRow).where(SpeciesRow.id == species_id).with_for_update(read=True))
        return self._session.get(SpeciesRow, species_id)

    def lock_key(self, species_id: uuid.UUID) -> uuid.UUID | None:
        """Keep the referenced catalog key available until the transaction ends."""
        return self._session.scalar(
            select(SpeciesRow.id).where(SpeciesRow.id == species_id)
            .with_for_update(read=True, key_share=True)
        )

    def search(self, query: str, limit: int) -> list[SpeciesRecord]:
        """Search public species names with deterministic relevance ordering."""
        canonical_exact = func.lower(
            SpeciesRow.canonical_chinese_name
        ) == query.casefold()
        scientific_exact = func.lower(SpeciesRow.scientific_name) == query.casefold()
        alias_exact = self._alias_match(query, "exact")
        canonical_prefix = SpeciesRow.canonical_chinese_name.istartswith(
            query, autoescape=True
        )
        scientific_prefix = SpeciesRow.scientific_name.istartswith(
            query, autoescape=True
        )
        alias_prefix = self._alias_match(query, "prefix")
        canonical_contains = SpeciesRow.canonical_chinese_name.icontains(
            query, autoescape=True
        )
        scientific_contains = SpeciesRow.scientific_name.icontains(
            query, autoescape=True
        )
        alias_contains = self._alias_match(query, "contains")

        relevance = case(
            (canonical_exact, 0),
            (scientific_exact, 1),
            (alias_exact, 2),
            (canonical_prefix, 3),
            (scientific_prefix, 4),
            (alias_prefix, 5),
            else_=6,
        )
        statement = (
            select(SpeciesRow)
            .where(
                or_(
                    canonical_contains,
                    scientific_contains,
                    alias_contains,
                )
            )
            .order_by(
                relevance,
                func.lower(SpeciesRow.canonical_chinese_name),
                func.lower(func.coalesce(SpeciesRow.scientific_name, "")),
                SpeciesRow.taxonomy_key,
                SpeciesRow.id,
            )
            .limit(limit)
        )
        return [_to_species(row) for row in self._session.scalars(statement)]

    @staticmethod
    def _alias_match(query: str, mode: str):
        aliases = func.jsonb_array_elements_text(
            SpeciesRow.aliases
        ).table_valued("value", joins_implicitly=True)
        value = aliases.c.value
        if mode == "exact":
            predicate = func.lower(value) == query.casefold()
        elif mode == "prefix":
            predicate = value.istartswith(query, autoescape=True)
        else:
            predicate = value.icontains(query, autoescape=True)
        return exists(select(1).select_from(aliases).where(predicate))


def _outing_sessions(outing_id: uuid.UUID) -> Select[tuple[SessionRow]]:
    return (
        select(SessionRow)
        .join(OutingMemoRow, SessionRow.outing_memo_id == OutingMemoRow.id)
        .where(OutingMemoRow.outing_id == outing_id)
    )


class OutingRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create_or_get(
        self, outing_id: uuid.UUID, created_at: datetime, title: str, place: str | None, obs_date: date | None,
    ) -> OutingRow:
        statement = (
            insert(OutingRow)
            .values(id=outing_id, created_at=created_at, title=title, place=place, obs_date=obs_date)
            .on_conflict_do_nothing(index_elements=[OutingRow.id])
            .returning(OutingRow)
        )
        row = self._session.scalars(statement).one_or_none()
        if row is None:
            row = self._session.scalars(select(OutingRow).where(OutingRow.id == outing_id)).one()
        return row

    def get_by_id(self, outing_id: uuid.UUID, *, lock: bool = False) -> OutingRow | None:
        statement = select(OutingRow).where(OutingRow.id == outing_id)
        if lock:
            statement = statement.with_for_update(read=True, key_share=True)
        return self._session.scalars(statement).one_or_none()

    def list_outings(self) -> list[OutingRow]:
        statement = select(OutingRow).order_by(OutingRow.created_at.desc(), OutingRow.id.desc())
        return list(self._session.scalars(statement))

    def get_for_update(self, outing_id: uuid.UUID) -> OutingRow | None:
        return self._session.scalar(select(OutingRow).where(OutingRow.id == outing_id).with_for_update())

    def lock_batches(self, outing_id: uuid.UUID) -> list[SessionRow]:
        statement = _outing_sessions(outing_id).order_by(SessionRow.id).with_for_update(of=SessionRow)
        return list(self._session.scalars(statement))

    def membership(self, outing_id: uuid.UUID) -> dict[uuid.UUID, uuid.UUID]:
        statement = _outing_sessions(outing_id).with_only_columns(SessionRow.id, SessionRow.outing_memo_id)
        return dict(self._session.execute(statement).tuples().all())

    def delete_group(self, outing: OutingRow, batches: list[SessionRow]) -> None:
        for batch in batches:
            batch.outing_memo_id = None
        self._session.flush()
        self._session.execute(delete(OutingMemoRow).where(OutingMemoRow.outing_id == outing.id))
        self._session.delete(outing)
        self._session.flush()
    def add_memo(self, outing_id: uuid.UUID, first_session: SessionRow) -> None:
        # The first confirmed session supplies the memo ID and original text.
        self._session.add(OutingMemoRow(id=first_session.id, outing_id=outing_id))
        self._session.flush()
        first_session.outing_memo_id = first_session.id


class SessionRepository:
    """Create and finalize one confirmed batch audit row."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_or_get(
        self,
        *,
        session_id: uuid.UUID,
        created_at: datetime,
        raw_text: str,
        user_id: uuid.UUID | None,
        client_token: uuid.UUID | None,
        confirmation_hash: str | None,
    ) -> tuple[SessionRow, bool]:
        statement = (
            insert(SessionRow)
            .values(
                id=session_id,
                created_at=created_at,
                raw_text=raw_text,
                status="processing",
                user_id=user_id,
                client_token=client_token,
                confirmation_hash=confirmation_hash,
            )
            .on_conflict_do_nothing(index_elements=[SessionRow.client_token])
            .returning(SessionRow)
        )
        created = self._session.scalars(statement).one_or_none()
        if created is not None:
            return created, True
        # PostgreSQL waits for the competing transaction before resolving the insert.
        existing = self._session.scalars(
            select(SessionRow).where(SessionRow.client_token == client_token)
        ).one()
        return existing, False

    def get_by_token(self, client_token: uuid.UUID, *, lock: bool = False) -> SessionRow | None:
        statement = select(SessionRow).where(SessionRow.client_token == client_token)
        if lock:
            statement = statement.with_for_update()
        return self._session.scalars(statement).one_or_none()

    def finish(self, row: SessionRow, status: str, result: BaseModel) -> None:
        row.status = status
        if row.client_token is not None:
            row.confirmation_result = result.model_dump(mode="json")
        self._session.flush()

    def get_by_id(self, session_id: uuid.UUID) -> SessionRow | None:
        """Read one confirmed-session audit row by ID."""
        return self._session.get(SessionRow, session_id)

    def list_for_outing(self, outing_id: uuid.UUID) -> list[SessionRow]:
        statement = _outing_sessions(outing_id).order_by(SessionRow.created_at, SessionRow.id)
        return list(self._session.scalars(statement))


class PhotoRepository:
    """Persist uploaded-file metadata and manage confirmed ownership links."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, metadata: PhotoMetadataInput) -> None:
        candidate = metadata.candidate
        self._session.add(
            PhotoRow(
                id=metadata.photo_id,
                content_hash=metadata.content_hash,
                storage_path=metadata.storage_path,
                original_filename=metadata.original_filename,
                mime_type=metadata.mime_type,
                size_bytes=metadata.size_bytes,
                species_label=(candidate.species_label if candidate else None),
                scientific_name=(candidate.scientific_name if candidate else None),
                confidence=(candidate.confidence if candidate else None),
                provider_candidate_id=(
                    candidate.provider_candidate_id if candidate else None
                ),
            )
        )
        self._session.flush()

    def create_or_get(
        self, metadata: PhotoMetadataInput
    ) -> tuple[PhotoRow, bool]:
        """Insert by content hash, or return the row created by another upload."""
        candidate = metadata.candidate
        statement = (
            insert(PhotoRow)
            .values(
                id=metadata.photo_id,
                content_hash=metadata.content_hash,
                storage_path=metadata.storage_path,
                original_filename=metadata.original_filename,
                mime_type=metadata.mime_type,
                size_bytes=metadata.size_bytes,
                species_label=(candidate.species_label if candidate else None),
                scientific_name=(candidate.scientific_name if candidate else None),
                confidence=(candidate.confidence if candidate else None),
                provider_candidate_id=(
                    candidate.provider_candidate_id if candidate else None
                ),
            )
            .on_conflict_do_nothing(index_elements=[PhotoRow.content_hash])
            .returning(PhotoRow)
        )
        created = self._session.scalars(statement).one_or_none()
        if created is not None:
            return created, True

        existing = self.get_by_hash(metadata.content_hash)
        if existing is None:
            raise RuntimeError("photo upsert did not return or find a row")
        return existing, False

    def get_by_hash(self, content_hash: str) -> PhotoRow | None:
        return self._session.scalar(select(PhotoRow).where(PhotoRow.content_hash == content_hash))

    def get_many(self, photo_ids: list[uuid.UUID]) -> dict[uuid.UUID, PhotoRow]:
        """Read existing photos by ID without locking or changing ownership."""
        if not photo_ids:
            return {}
        rows = self._session.scalars(
            select(PhotoRow).where(PhotoRow.id.in_(photo_ids))
        ).all()
        return {row.id: row for row in rows}

    def list_for_observations(
        self, observation_ids: list[uuid.UUID]
    ) -> list[PhotoRow]:
        """Read linked photos in deterministic content-hash order."""
        if not observation_ids:
            return []
        return list(
            self._session.scalars(
                select(PhotoRow)
                .where(PhotoRow.observation_id.in_(observation_ids))
                .order_by(PhotoRow.content_hash)
            ).all()
        )

    def list_for_sessions(self, session_ids: list[uuid.UUID]) -> list[PhotoRow]:
        if not session_ids:
            return []
        statement = select(PhotoRow).where(PhotoRow.session_id.in_(session_ids)).order_by(PhotoRow.content_hash)
        return list(self._session.scalars(statement))

    def lock_many(self, photo_ids: list[uuid.UUID]) -> dict[uuid.UUID, PhotoRow]:
        if not photo_ids:
            return {}
        rows = self._session.scalars(
            select(PhotoRow)
            .where(PhotoRow.id.in_(photo_ids))
            .order_by(PhotoRow.id)
            .with_for_update()
        ).all()
        return {row.id: row for row in rows}

    def assign_session(
        self, rows: list[PhotoRow], session_id: uuid.UUID
    ) -> None:
        for row in rows:
            row.session_id = session_id
        self._session.flush()

    def assign_observation(
        self, rows: list[PhotoRow], observation_id: uuid.UUID
    ) -> None:
        for row in rows:
            row.observation_id = observation_id
        self._session.flush()


def _observation_statement(filters: ObservationFilters) -> Select[tuple[ObservationRow]]:
    return select(ObservationRow).where(*_observation_predicates(filters))


def _observation_predicates(filters: ObservationFilters):
    predicates = []
    if filters.place is not None:
        predicates.extend((
            ObservationRow.place.is_not(None),
            ObservationRow.place.contains(filters.place, autoescape=True),
        ))
    if filters.species_label is not None:
        predicates.extend((
            ObservationRow.species.is_not(None),
            ObservationRow.species.contains(filters.species_label, autoescape=True),
        ))
    if filters.species_id is not None:
        predicates.append(ObservationRow.species_id == filters.species_id)
    if filters.place_values is not None:
        predicates.append(ObservationRow.place.in_(filters.place_values))
    if filters.species_ids is not None:
        predicates.append(ObservationRow.species_id.in_(filters.species_ids))
    if filters.outing_id is not None:
        session_ids = _outing_sessions(filters.outing_id).with_only_columns(SessionRow.id)
        predicates.append(ObservationRow.session_id.in_(session_ids))
    if filters.confirmed_species_only:
        # A non-null foreign key guarantees that the catalog entry still exists.
        predicates.extend((ObservationRow.identity_status == "confirmed", ObservationRow.species_id.is_not(None)))
    if filters.require_valid_date:
        predicates.extend((
            ObservationRow.obs_date.op("~")(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"),
            func.pg_input_is_valid(ObservationRow.obs_date, "date"),
        ))
    if filters.require_obs_date:
        predicates.append(ObservationRow.obs_date.is_not(None))
    # Bound comparisons already exclude NULL and keep legacy dates as text.
    if filters.date_from is not None:
        predicates.append(ObservationRow.obs_date >= filters.date_from)
    if filters.date_to is not None:
        predicates.append(ObservationRow.obs_date <= filters.date_to)
    return predicates


def _parse_timestamp(value: str) -> datetime:
    """Parse the ISO timestamp generated by AppendLogTool."""
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _to_observation(row: ObservationRow) -> Observation:
    """Map a database row back to the provider-neutral pydantic model."""
    return Observation(
        id=str(row.id),
        timestamp=row.timestamp.isoformat(),
        place=row.place,
        obs_date=row.obs_date,
        time_of_day=row.time_of_day,
        species=row.species,
        count=row.count,
        behavior=row.behavior,
        raw_note=row.raw_note,
        confidence=row.confidence,
        source=row.source,
        flags=list(row.flags),
    )


def _to_species(row: SpeciesRow) -> SpeciesRecord:
    return SpeciesRecord(
        id=row.id,
        taxonomy_source=row.taxonomy_source,
        taxonomy_key=row.taxonomy_key,
        canonical_chinese_name=row.canonical_chinese_name,
        scientific_name=row.scientific_name,
        aliases=list(row.aliases),
    )
