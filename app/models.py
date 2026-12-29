"""Relational ORM models separating current profile state from change history."""

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator[datetime]):
    """Ensures timestamps always round-trip as timezone-aware UTC datetimes on SQLite."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, _dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def process_result_value(self, value: datetime | None, _dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


class Student(Base):
    """Canonical student record anchoring foreign keys and existence checks."""

    __tablename__ = "students"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    notes: Mapped[list["StudentNote"]] = relationship(
        back_populates="student", cascade="all, delete-orphan"
    )
    items: Mapped[list["ProfileItem"]] = relationship(
        back_populates="student", cascade="all, delete-orphan"
    )
    changes: Mapped[list["ProfileChange"]] = relationship(
        back_populates="student", cascade="all, delete-orphan"
    )


class StudentNote(Base):
    """Immutable log of submitted student notes with SHA-256 deduplication."""

    __tablename__ = "student_notes"
    __table_args__ = (
        UniqueConstraint("student_id", "content_hash", name="uq_student_note_hash"),
        Index("ix_student_notes_student_created", "student_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("students.id", ondelete="CASCADE"), nullable=False
    )
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    extractor_used: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, nullable=False
    )

    student: Mapped["Student"] = relationship(back_populates="notes")
    changes: Mapped[list["ProfileChange"]] = relationship(back_populates="note")


class ProfileItem(Base):
    """Current structured state of a single skill, interest, experience, or goal."""

    __tablename__ = "profile_items"
    __table_args__ = (
        UniqueConstraint(
            "student_id",
            "category",
            "normalized_value",
            name="uq_student_category_norm_value",
        ),
        CheckConstraint(
            "category IN ('skill', 'interest', 'experience', 'goal')",
            name="ck_profile_item_category",
        ),
        Index(
            "ix_profile_items_student_cat_active",
            "student_id",
            "category",
            "is_active",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("students.id", ondelete="CASCADE"), nullable=False
    )
    category: Mapped[str] = mapped_column(String(20), nullable=False)
    value: Mapped[str] = mapped_column(String(200), nullable=False)
    normalized_value: Mapped[str] = mapped_column(String(200), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    student: Mapped["Student"] = relationship(back_populates="items")
    changes: Mapped[list["ProfileChange"]] = relationship(back_populates="profile_item")


class ProfileChange(Base):
    """Append-only audit trail linking every profile mutation to its source note."""

    __tablename__ = "profile_changes"
    __table_args__ = (
        CheckConstraint(
            "action IN ('added', 'removed', 'reactivated')",
            name="ck_profile_change_action",
        ),
        Index("ix_profile_changes_student_created", "student_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("students.id", ondelete="CASCADE"), nullable=False
    )
    note_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("student_notes.id", ondelete="CASCADE"), nullable=False
    )
    profile_item_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("profile_items.id", ondelete="CASCADE"), nullable=False
    )
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    previous_value: Mapped[str | None] = mapped_column(String(200), nullable=True)
    new_value: Mapped[str | None] = mapped_column(String(200), nullable=True)
    previous_active: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    new_active: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, nullable=False
    )

    student: Mapped["Student"] = relationship(back_populates="changes")
    note: Mapped["StudentNote"] = relationship(back_populates="changes")
    profile_item: Mapped["ProfileItem"] = relationship(back_populates="changes")
