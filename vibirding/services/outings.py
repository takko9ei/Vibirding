"""Outing contracts and explicit creation."""

from contextlib import nullcontext
from datetime import date, datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator
from sqlalchemy.orm import Session

from ..db.models import OutingRow
from ..db.repository import OutingRepository
from ..db.session import SessionFactory
from ..schemas import ObservationPhoto, ObservationSummary
from .observation_query import observation_date_issue


class OutingNotFoundError(LookupError):
    """The requested outing does not exist."""


class OutingConflictError(ValueError):
    """The outing ID already belongs to a different creation request."""


class OutingCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outing_id: UUID
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    place: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None
    obs_date: date | None = None

    @field_validator("place")
    @classmethod
    def normalize_place(cls, value: str | None) -> str | None:
        return value or None

    @field_validator("obs_date", mode="before")
    @classmethod
    def validate_date(cls, value: object) -> date | None:
        if value is None or type(value) is date:
            return value
        if isinstance(value, str) and observation_date_issue(value) is None:
            return date.fromisoformat(value)
        raise ValueError("obs_date must use YYYY-MM-DD")


class OutingSummary(BaseModel):
    outing_id: UUID
    created_at: datetime
    title: str
    place: str | None
    obs_date: date | None

    @staticmethod
    def from_row(row: OutingRow) -> "OutingSummary":
        return OutingSummary(
            outing_id=row.id, created_at=row.created_at, title=row.title, place=row.place, obs_date=row.obs_date,
        )


class OutingListResponse(BaseModel):
    items: list[OutingSummary]


class OutingSession(BaseModel):
    session_id: UUID
    created_at: datetime
    status: str
    photos: list[ObservationPhoto]


class OutingMemo(BaseModel):
    memo_id: UUID
    raw_text: str
    sessions: list[OutingSession]


class OutingObservation(ObservationSummary):
    session_id: UUID
    date_issue: Literal["missing", "invalid"] | None


class OutingSpecies(BaseModel):
    species_id: UUID
    canonical_chinese_name: str


class OutingDetail(OutingSummary):
    memos: list[OutingMemo]
    observations: list[OutingObservation]
    species: list[OutingSpecies]


class OutingWriteService:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    def create_outing(self, request: OutingCreateRequest, *, session: Session | None = None) -> OutingSummary:
        with self._session_factory.begin() if session is None else nullcontext(session) as db:
            row = OutingRepository(db).create_or_get(
                request.outing_id, datetime.now(timezone.utc), request.title, request.place, request.obs_date,
            )
            if (row.title, row.place, row.obs_date) != (request.title, request.place, request.obs_date):
                raise OutingConflictError
            return OutingSummary.from_row(row)

    @staticmethod
    def update_outing(session: Session, expected: OutingSummary, changes: dict) -> None:
        row = OutingWriteService._lock_expected(session, expected)
        for field, value in changes.items():
            setattr(row, field, value)
        session.flush()

    @staticmethod
    def delete_outing(session: Session, expected: OutingSummary, membership: dict[UUID, UUID]) -> None:
        row = OutingWriteService._lock_expected(session, expected)
        repository = OutingRepository(session)
        batches = repository.lock_batches(row.id)
        # A continuation can commit while waiting for its previous batch's lock.
        if {batch.id for batch in batches} != membership.keys() or repository.membership(row.id) != membership:
            raise OutingConflictError
        repository.delete_group(row, batches)

    @staticmethod
    def _lock_expected(session: Session, expected: OutingSummary) -> OutingRow:
        row = OutingRepository(session).get_for_update(expected.outing_id)
        if row is None:
            raise OutingNotFoundError
        if OutingSummary.from_row(row) != expected:
            raise OutingConflictError
        return row
