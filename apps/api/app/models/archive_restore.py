import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, JSON, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.import_record import utc_now


class ArchiveRestoreReceipt(Base):
    """A successful restore, retained independently of task retention."""
    __tablename__ = "archive_restore_receipts"

    owner_user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    content_digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    restore_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, unique=True)
    result: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class ArchiveRestoreAccount(Base):
    """Validated source identities and durable admin choices for one preview."""
    __tablename__ = "archive_restore_accounts"
    __table_args__ = (CheckConstraint("decision IN ('ROOT', 'NEW', 'EXISTING', 'UNSET')", name="ck_archive_restore_account_decision"),)

    preview_job_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("background_jobs.id", ondelete="CASCADE"), primary_key=True)
    source_key: Mapped[str] = mapped_column(String(120), primary_key=True)
    source_role: Mapped[str] = mapped_column(String(20), nullable=False)
    normalized_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    decision: Mapped[str] = mapped_column(String(16), nullable=False, default="UNSET")
    target_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class ArchivePreferenceAdoption(Base):
    """A user's explicit choice to adopt preferences from a mapped system archive."""

    __tablename__ = "archive_preference_adoptions"
    __table_args__ = (
        CheckConstraint("status IN ('PENDING', 'ADOPTED', 'KEPT')", name="ck_archive_preference_adoption_status"),
        Index("ix_archive_preference_adoptions_owner_status", "owner_user_id", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    content_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    source_key: Mapped[str] = mapped_column(String(120), nullable=False)
    preference_payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="PENDING")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


Index(
    "uq_archive_preference_adoptions_source",
    ArchivePreferenceAdoption.owner_user_id,
    ArchivePreferenceAdoption.content_digest,
    ArchivePreferenceAdoption.source_key,
    unique=True,
)
