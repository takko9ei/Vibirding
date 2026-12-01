"""C4 review provenance and confirmation contracts."""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from ..schemas import BatchWriteResult, DraftObservation, ParseResult, QuickMemoTrip

ContextField = Literal["obs_date", "place", "time_of_day"]


class MemoSourceSpan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: int = Field(ge=0)
    end: int = Field(gt=0)


class MemoReviewPhoto(BaseModel):
    model_config = ConfigDict(extra="forbid")

    photo_id: UUID
    url: str = Field(pattern=r"^/media/[0-9a-f]{64}\.jpg$")
    original_filename: str
    species_label: str | None
    confidence: float | None
    status: Literal["matched", "unmatched", "ambiguous", "unmapped", "unrecognized", "failed"]
    client_draft_id: str | None
    warning: str | None


class MemoReviewSource(ParseResult):
    mode: Literal["memo_review"]
    memo_status: Literal["parsed", "unparsed"]
    trip: QuickMemoTrip
    media_ids: list[UUID]
    excerpts: dict[str, MemoSourceSpan]
    context_sources: dict[ContextField, MemoSourceSpan]
    photos: list[MemoReviewPhoto]


class MemoReviewPreview(MemoReviewSource):
    raw_text: str

    def validate_sources(self) -> bool:
        if not self.raw_text.strip() or self.memo_status != "parsed":
            return False
        if len(set(self.media_ids)) != len(self.media_ids) or self.media_ids != [photo.photo_id for photo in self.photos]:
            return False
        drafts = {draft.client_draft_id: draft for draft in self.draft_observations}
        if len(drafts) != len(self.draft_observations):
            return False
        if set(self.excerpts) != {key for key, draft in drafts.items() if draft.source == "user"}:
            return False
        for span in (*self.excerpts.values(), *self.context_sources.values()):
            if not 0 <= span.start < span.end <= len(self.raw_text):
                return False
        for key, span in self.excerpts.items():
            if self.raw_text[span.start:span.end] != drafts[key].raw_note:
                return False
        links = [(photo_id, key) for key, draft in drafts.items() for photo_id in draft.photo_ids]
        if len({photo_id for photo_id, _ in links}) != len(links):
            return False
        assignments = {photo.photo_id: photo.client_draft_id for photo in self.photos}
        if assignments != {**dict.fromkeys(self.media_ids), **dict(links)}:
            return False
        return all(draft.source == "user" or draft.source == "bird_id" and draft.photo_ids for draft in drafts.values())


class MemoReviewConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmed: StrictBool
    client_token: UUID
    observations: Annotated[list[DraftObservation], Field(min_length=1)]
    preview: MemoReviewPreview | None = None
    previous_token: UUID | None = None
    outing_id: UUID | None = None

    @model_validator(mode="after")
    def require_one_source(self) -> MemoReviewConfirmRequest:
        if (self.preview is None) == (self.previous_token is None):
            raise ValueError("provide exactly one of preview and previous_token")
        if self.previous_token == self.client_token:
            raise ValueError("a continuation requires a new token")
        if self.previous_token is not None and self.outing_id is not None:
            raise ValueError("a continuation inherits its outing")
        return self


class MemoReviewState(BaseModel):
    """Stored in the existing confirmation snapshot; raw text lives on the session."""

    model_config = ConfigDict(extra="forbid")

    source: MemoReviewSource
    observations: list[DraftObservation]
    result: BatchWriteResult
    available_media_ids: list[UUID]
    previous_token: UUID | None
    continued_by: UUID | None = None


class MemoReviewConfirmation(MemoReviewState):
    client_token: UUID
    raw_text: str
    status: Literal["completed", "partial", "failed"]
