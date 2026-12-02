"""Typed conditions and input adapters for observation reads."""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import date
from typing import Literal
from uuid import UUID


def observation_date_issue(value: str | None) -> Literal["missing", "invalid"] | None:
    if value is None or not value.strip():
        return "missing"
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return "invalid"
    # fromisoformat also accepts compact and ISO week dates.
    return None if parsed.isoformat() == value else "invalid"


class ObservationQueryError(ValueError):
    """The requested query falls outside the supported read contract."""


class ObservationCursorError(ObservationQueryError):
    """The cursor is invalid for the requested filters."""


@dataclass(frozen=True)
class ObservationFilters:
    place: str | None = None
    species_label: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    require_obs_date: bool = False
    species_id: UUID | None = None
    place_values: tuple[str, ...] | None = None
    species_ids: tuple[UUID, ...] | None = None
    outing_id: UUID | None = None
    require_valid_date: bool = False
    confirmed_species_only: bool = False

    def digest(self) -> str:
        filters = asdict(self)
        # Preserve cursors issued before the dialogue-specific conditions existed.
        for name in ("place_values", "species_ids", "outing_id"):
            if filters[name] is None:
                del filters[name]
        for name in ("require_valid_date", "confirmed_species_only"):
            if not filters[name]:
                del filters[name]
        payload = json.dumps(filters, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(payload.encode()).hexdigest()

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
    """Exclusive sequence boundary for one set of filters."""

    sequence_no: int
    filters_digest: str

    def encode(self) -> str:
        payload = json.dumps([1, self.sequence_no, self.filters_digest], separators=(",", ":"))
        return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")

    @classmethod
    def decode(cls, token: str) -> ObservationCursor:
        if len(token) > 128:
            raise ObservationCursorError("invalid cursor")
        try:
            payload = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
            version, sequence_no, digest = json.loads(payload)
        except (ValueError, TypeError) as error:
            raise ObservationCursorError("invalid cursor") from error
        if (
            type(version) is not int or version != 1
            or type(sequence_no) is not int or not -(2**63) <= sequence_no < 2**63
            or not isinstance(digest, str)
        ):
            raise ObservationCursorError("invalid cursor")
        cursor = cls(sequence_no, digest)
        if cursor.encode() != token:
            raise ObservationCursorError("invalid cursor")
        return cursor


@dataclass(frozen=True)
class ObservationListQuery:
    filters: ObservationFilters
    page: ObservationPage
    cursor: ObservationCursor | None = None

    def __post_init__(self) -> None:
        if self.cursor is not None and self.cursor.filters_digest != self.filters.digest():
            raise ObservationCursorError("cursor filters do not match")

    @classmethod
    def for_web(
        cls,
        *,
        limit: int,
        place: str | None,
        species: str | None,
        date_from: date | None,
        date_to: date | None,
        species_id: UUID | None = None,
        cursor: str | None = None,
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
                species_id=species_id,
            ),
            page=page,
            cursor=ObservationCursor.decode(cursor) if cursor is not None else None,
        )
