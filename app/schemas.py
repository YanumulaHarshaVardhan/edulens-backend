"""Pydantic v2 schemas for API requests, responses, and strict AI extraction validation."""

from datetime import datetime
from enum import Enum
import re

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.config import get_settings

STUDENT_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def normalize_student_id(student_id: str) -> str:
    """Validate and normalize a student ID to lowercase."""
    cleaned = student_id.strip()
    if not STUDENT_ID_PATTERN.match(cleaned):
        raise ValueError(
            "Student ID must be 1-64 characters using only letters, numbers, '-' or '_'."
        )
    return cleaned.lower()


def clean_display_text(value: str) -> str:
    """Collapse surrounding and repeated internal whitespace while preserving casing."""
    return " ".join(value.strip().split())


def normalize_text(value: str) -> str:
    """Normalize text for case-insensitive, whitespace-insensitive deduplication."""
    return clean_display_text(value).lower()


class Category(str, Enum):
    SKILL = "skill"
    INTEREST = "interest"
    EXPERIENCE = "experience"
    GOAL = "goal"


class ChangeAction(str, Enum):
    ADDED = "added"
    REMOVED = "removed"
    REACTIVATED = "reactivated"


class OperationType(str, Enum):
    ADD_SKILL = "add_skill"
    ADD_INTEREST = "add_interest"
    REMOVE_INTEREST = "remove_interest"
    ADD_EXPERIENCE = "add_experience"
    ADD_GOAL = "add_goal"
    REPLACE_GOAL = "replace_goal"


class UpdateNoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str = Field(
        ...,
        description="Natural-language update describing student progress or changes.",
        examples=[
            "I dropped biology club, built a Discord bot in TypeScript, and now want a remote backend internship."
        ],
    )

    @field_validator("note")
    @classmethod
    def validate_note(cls, value: str) -> str:
        settings = get_settings()
        if len(value) > settings.max_raw_note_length:
            raise ValueError(
                f"Note exceeds maximum raw length of {settings.max_raw_note_length} characters."
            )
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Note cannot be empty or whitespace-only.")
        if len(cleaned) > settings.max_note_length:
            raise ValueError(
                f"Note exceeds maximum length of {settings.max_note_length} characters."
            )
        return cleaned


class ExtractionOperation(BaseModel):
    """Single validated operation emitted by Gemini or the rule-based extractor."""

    model_config = ConfigDict(extra="forbid")

    op: OperationType
    value: str
    previous_value: str | None = None

    @field_validator("value")
    @classmethod
    def validate_value(cls, value: str) -> str:
        cleaned = clean_display_text(value)
        if not cleaned:
            raise ValueError("Extracted value cannot be empty.")
        if len(cleaned) > 200:
            raise ValueError("Extracted value cannot exceed 200 characters.")
        return cleaned

    @field_validator("previous_value")
    @classmethod
    def validate_previous_value(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = clean_display_text(value)
        if not cleaned:
            return None
        if len(cleaned) > 200:
            raise ValueError("previous_value cannot exceed 200 characters.")
        return cleaned

    @model_validator(mode="after")
    def validate_previous_value_usage(self) -> "ExtractionOperation":
        if self.previous_value is not None and self.op != OperationType.REPLACE_GOAL:
            raise ValueError("previous_value is only allowed for replace_goal operations.")
        return self


class ExtractionResult(BaseModel):
    """Top-level strict container for structured extraction output."""

    model_config = ConfigDict(extra="forbid")

    operations: list[ExtractionOperation] = Field(default_factory=list, max_length=25)


class AppliedChange(BaseModel):
    category: Category
    action: ChangeAction
    previous_value: str | None = None
    new_value: str | None = None


class SkippedOperation(BaseModel):
    op: OperationType
    value: str
    reason: str


class NoteUpdateResponse(BaseModel):
    student_id: str
    student_created: bool
    note_id: int
    duplicate_note: bool
    extractor_used: str
    changes_applied: list[AppliedChange]
    skipped_operations: list[SkippedOperation]
    message: str


class ProfileItemView(BaseModel):
    value: str
    created_at: datetime
    updated_at: datetime


class ChangeHistoryItem(BaseModel):
    id: int
    category: Category
    action: ChangeAction
    previous_value: str | None = None
    new_value: str | None = None
    previous_active: bool | None = None
    new_active: bool | None = None
    note_id: int
    source_note: str
    created_at: datetime


class StudentProfileResponse(BaseModel):
    student_id: str
    skills: list[ProfileItemView]
    interests: list[ProfileItemView]
    experiences: list[ProfileItemView]
    goals: list[ProfileItemView]
    recent_changes: list[ChangeHistoryItem]
    created_at: datetime
    updated_at: datetime
