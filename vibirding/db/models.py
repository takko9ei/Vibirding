"""SQLAlchemy ORM mappings for the current database slice."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Declarative base shared by migrations and ORM mappings."""


class DialogueWriteAuditRow(Base):
    """Committed dialogue confirmation and its exact reviewed change."""

    __tablename__ = "dialogue_write_audit"
    __table_args__ = (
        CheckConstraint(
            "intent IN ('create_observation', 'update_observation', 'delete_observation', "
            "'create_outing', 'update_outing', 'delete_outing')",
            name="ck_dialogue_write_audit_intent",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    intent: Mapped[str] = mapped_column(Text, nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class SpeciesRow(Base):
    """Provider-backed species catalog used as the stable matching key."""

    __tablename__ = "species"
    __table_args__ = (
        UniqueConstraint(
            "taxonomy_source", "taxonomy_key", name="uq_species_source_key"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    canonical_chinese_name: Mapped[str] = mapped_column(Text, nullable=False)
    scientific_name: Mapped[str | None] = mapped_column(Text)
    taxonomy_source: Mapped[str] = mapped_column(Text, nullable=False)
    taxonomy_key: Mapped[str] = mapped_column(Text, nullable=False)
    aliases: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )


class OutingRow(Base):
    """One outing explicitly created by the user."""

    __tablename__ = "outings"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    place: Mapped[str | None] = mapped_column(Text)
    obs_date: Mapped[date | None] = mapped_column(Date)


class OutingMemoRow(Base):
    """The identity of a confirmed memo and its explicit outing."""

    __tablename__ = "outing_memos"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("sessions.id", name="fk_outing_memos_first_session_id", ondelete="RESTRICT", use_alter=True),
        primary_key=True,
    )
    outing_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("outings.id", name="fk_outing_memos_outing_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )


class SessionRow(Base):
    """One explicitly confirmed multi-observation submission."""

    __tablename__ = "sessions"
    __table_args__ = (UniqueConstraint("client_token", name="uq_sessions_client_token"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    client_token: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    confirmation_hash: Mapped[str | None] = mapped_column(Text)
    confirmation_result: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    outing_memo_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("outing_memos.id", name="fk_sessions_outing_memo_id", ondelete="RESTRICT"),
        index=True,
    )


class ObservationRow(Base):
    """Database representation of the v1-compatible Observation."""

    __tablename__ = "observations"
    __table_args__ = (
        CheckConstraint("version > 0", name="ck_observations_version_positive"),
        CheckConstraint(
            "identity_status IN ('confirmed', 'pending_review', 'unmapped')",
            name="ck_observations_identity_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    sequence_no: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=False),
        unique=True,
        nullable=False,
    )
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"), nullable=False)
    place: Mapped[str | None] = mapped_column(Text)
    obs_date: Mapped[str | None] = mapped_column(Text)
    time_of_day: Mapped[str | None] = mapped_column(Text)
    species: Mapped[str | None] = mapped_column(Text)
    species_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("species.id", ondelete="SET NULL"),
    )
    identity_status: Mapped[str] = mapped_column(Text, server_default="unmapped", nullable=False)
    unresolved_species_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("sessions.id", ondelete="SET NULL"),
    )
    count: Mapped[int | None] = mapped_column(Integer)
    behavior: Mapped[str | None] = mapped_column(Text)
    raw_note: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    flags: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))


class PhotoRow(Base):
    """Metadata and ownership for a content-addressed media file."""

    __tablename__ = "photos"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    content_hash: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    original_filename: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    species_label: Mapped[str | None] = mapped_column(Text)
    scientific_name: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Float)
    provider_candidate_id: Mapped[str | None] = mapped_column(Text)
    species_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("species.id", ondelete="SET NULL"),
    )
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("sessions.id", ondelete="SET NULL"),
    )
    observation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("observations.id", ondelete="SET NULL"),
    )
