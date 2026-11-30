"""Aggregate confirmed species and expose gaps in identity and dates."""

from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Literal
from uuid import UUID

from sqlalchemy import text

from ..db.models import ObservationRow, SpeciesRow
from ..db.repository import ObservationRepository, SpeciesRepository
from ..db.session import SessionFactory
from ..schemas import (
    LifeListObservation,
    LifeListResponse,
    LifeListReviewGroup,
    LifeListReviewRequest,
    LifeListReviewResult,
    LifeListReviewTarget,
    LifeListSpecies,
    LifeListSpeciesResponse,
)


class LifeListSpeciesNotFoundError(LookupError):
    """No confirmed observation belongs to the requested catalog species."""


class LifeListReviewConflictError(ValueError):
    """A review target or its catalog association no longer matches the request."""


class LifeListService:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    def list_species(self) -> LifeListResponse:
        groups: dict[UUID, tuple[SpeciesRow, list[tuple[LifeListObservation, int]]]] = {}
        review_groups: dict[tuple[UUID | None, str, UUID | None], list[LifeListReviewTarget]] = {}
        pending_review = []
        unmapped = []
        unknown_dates = []
        with self._session_factory() as session:
            for row, species, member in ObservationRepository(session).life_list_rows():
                observation = _to_observation(row, member)
                if member and species is not None:
                    groups.setdefault(species.id, (species, []))[1].append(
                        (observation, row.sequence_no)
                    )
                elif observation.identity_status == "pending_review":
                    pending_review.append(observation)
                    key = (species.id, species.canonical_chinese_name, None) if species else (
                        None, row.species or "未填写物种标签", row.unresolved_species_id,
                    )
                    review_groups.setdefault(key, []).append(
                        LifeListReviewTarget(observation_id=row.id, version=row.version)
                    )
                else:
                    unmapped.append(observation)
                if observation.date_issue is not None:
                    unknown_dates.append(observation)

            items = [_summarize(species, entries).species for species, entries in groups.values()]
        items.sort(key=lambda species: (species.canonical_chinese_name, species.species_id))
        return LifeListResponse(
            species_count=len(items), items=items, pending_review=pending_review,
            pending_review_groups=[
                LifeListReviewGroup(
                    species_id=species_id, species_label=label,
                    observation_count=len(targets), observations=targets,
                )
                for (species_id, label, _), targets in sorted(
                    review_groups.items(), key=lambda entry: entry[0][1],
                )
            ],
            unmapped=unmapped, unknown_dates=unknown_dates,
        )

    def get_species(self, species_id: UUID) -> LifeListSpeciesResponse:
        with self._session_factory() as session:
            rows = ObservationRepository(session).life_list_rows(species_id)
            species = rows[0][1] if rows else None
            if species is None:
                raise LifeListSpeciesNotFoundError(species_id)
            entries = [(_to_observation(row, member), row.sequence_no) for row, _, member in rows]
            return _summarize(species, entries)

    def confirm_review(self, request: LifeListReviewRequest) -> LifeListReviewResult:
        with self._session_factory.begin() as session:
            # Lock the catalog key first, as a catalog deletion can also lock observations.
            if SpeciesRepository(session).lock_key(request.species_id) is None:
                raise LifeListReviewConflictError
            repository = ObservationRepository(session)
            rows = repository.lock_many([target.observation_id for target in request.observations])
            pending = []
            for target in request.observations:
                row = rows.get(target.observation_id)
                if row is None or row.species_id != request.species_id:
                    raise LifeListReviewConflictError
                if row.identity_status == "confirmed" and row.version == target.version + 1:
                    # An immediate replay observes the already committed transition.
                    continue
                if row.identity_status != "pending_review" or row.version != target.version:
                    raise LifeListReviewConflictError
                pending.append(row)

            repository.confirm_identities(pending)
        return LifeListReviewResult(confirmed_count=len(pending))

    def backfill_identities(self, *, apply: bool = False) -> Counter[tuple[str, UUID]]:
        with self._session_factory.begin() as session:
            if not apply:
                session.execute(text("SET TRANSACTION READ ONLY"))
            repository = ObservationRepository(session)
            candidates = repository.identity_backfill_rows(lock=apply)
            counts = Counter((species.canonical_chinese_name, species.id) for _, species in candidates)
            if apply:
                repository.confirm_identities([row for row, _ in candidates])
        return counts


def _date_issue(value: str | None) -> Literal["missing", "invalid"] | None:
    if value is None or not value.strip():
        return "missing"
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return "invalid"
    # fromisoformat also accepts compact and ISO week dates.
    return None if parsed.isoformat() == value else "invalid"


def _to_observation(row: ObservationRow, member: bool) -> LifeListObservation:
    if member:
        status = "confirmed"
    elif row.identity_status == "unmapped":
        status = "unmapped"
    else:
        status = "pending_review"
    return LifeListObservation(
        observation_id=row.id, species_id=row.species_id, species_label=row.species,
        place=row.place, obs_date=row.obs_date, timestamp=row.timestamp,
        identity_status=status, unresolved_species_id=row.unresolved_species_id,
        date_issue=_date_issue(row.obs_date),
    )


def _summarize(
    species: SpeciesRow, entries: list[tuple[LifeListObservation, int]],
) -> LifeListSpeciesResponse:
    # Only canonical date strings take part in date ordering.
    entries.sort(key=lambda entry: (
        entry[0].date_issue is not None,
        entry[0].obs_date if entry[0].date_issue is None else "",
        entry[0].timestamp,
        entry[1],
    ))
    observations = [observation for observation, _ in entries]
    dated = [observation for observation in observations if observation.date_issue is None]
    return LifeListSpeciesResponse(
        species=LifeListSpecies(
            species_id=species.id, canonical_chinese_name=species.canonical_chinese_name,
            scientific_name=species.scientific_name, observation_count=len(observations),
            first_seen=dated[0] if dated else None, last_seen=dated[-1] if dated else None,
        ),
        observations=observations,
    )
