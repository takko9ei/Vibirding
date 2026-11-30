"""Typed conditions and input adapters for observation reads."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from uuid import UUID


class ObservationQueryError(ValueError):
    """The requested query falls outside the supported read contract."""


@dataclass(frozen=True)
class ObservationFilters:
    place: str | None = None
    species_label: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    require_obs_date: bool = False
    species_id: UUID | None = None

    def __post_init__(self) -> None:
        if self.species_id is not None:
            raise ObservationQueryError("species_id filtering is not supported")

    @classmethod
    def for_legacy_log(
        cls,
        place: str | None,
        species: str | None,
        date_range: str | None,
    ) -> ObservationFilters:
        start, separator, end = (date_range or "").partition("..")
        # A delimiter alone still requires a non-NULL date in the legacy log.
        return cls(
            place=place,
            species_label=species,
            date_from=(start.strip() or None) if separator else None,
            date_to=(end.strip() or None) if separator else None,
            require_obs_date=bool(separator),
        )


@dataclass(frozen=True)
class ObservationPage:
    limit: int = 20
    offset: int = 0

    def __post_init__(self) -> None:
        if not 1 <= self.limit <= 100:
            raise ObservationQueryError("limit must be between 1 and 100")
        if self.offset != 0:
            raise ObservationQueryError("nonzero offsets are not supported")


@dataclass(frozen=True)
class ObservationCursor:
    """Reserved exclusive sequence boundary for descending traversal."""

    sequence_no: int


@dataclass(frozen=True)
class ObservationListQuery:
    filters: ObservationFilters
    page: ObservationPage

    @classmethod
    def for_web(
        cls,
        *,
        limit: int,
        place: str | None,
        species: str | None,
        date_from: date | None,
        date_to: date | None,
    ) -> ObservationListQuery:
        page = ObservationPage(limit=limit)
        if date_from is not None and date_to is not None and date_from > date_to:
            raise ObservationQueryError("date_from must not be after date_to")
        return cls(
            filters=ObservationFilters(
                place=(place or "").strip() or None,
                species_label=(species or "").strip() or None,
                date_from=date_from.isoformat() if date_from is not None else None,
                date_to=date_to.isoformat() if date_to is not None else None,
            ),
            page=page,
        )
