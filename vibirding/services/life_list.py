"""Aggregate confirmed species and expose gaps in identity and dates."""

from __future__ import annotations

from datetime import date
from typing import Literal
from uuid import UUID

from ..db.models import ObservationRow, SpeciesRow
from ..db.repository import ObservationRepository
from ..db.session import SessionFactory
from ..schemas import (
    LifeListObservation,
    LifeListResponse,
    LifeListSpecies,
    LifeListSpeciesResponse,
)


class LifeListSpeciesNotFoundError(LookupError):
    """No confirmed observation belongs to the requested catalog species."""


class LifeListService:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    def list_species(self) -> LifeListResponse:
        groups: dict[UUID, tuple[SpeciesRow, list[tuple[LifeListObservation, int]]]] = {}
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
                else:
                    unmapped.append(observation)
                if observation.date_issue is not None:
                    unknown_dates.append(observation)

            items = [_summarize(species, entries).species for species, entries in groups.values()]
        items.sort(key=lambda species: (species.canonical_chinese_name, species.species_id))
        return LifeListResponse(
            species_count=len(items), items=items, pending_review=pending_review,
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
