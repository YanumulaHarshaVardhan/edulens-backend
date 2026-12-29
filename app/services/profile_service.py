"""Transactional business logic for updating and reading student living profiles."""

import hashlib
import re
import time

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session, joinedload

from app.models import ProfileChange, ProfileItem, Student, StudentNote, utcnow
from app.schemas import (
    AppliedChange,
    Category,
    ChangeAction,
    ChangeHistoryItem,
    ExtractionOperation,
    NoteUpdateResponse,
    OperationType,
    ProfileItemView,
    SkippedOperation,
    StudentProfileResponse,
    normalize_text,
)
from app.services.extractor import InvalidExtractionOutputError, NoteExtractor

MAX_LOCK_RETRIES = 6
LOCK_RETRY_BASE_SECONDS = 0.02

_ADD_OP_TO_CATEGORY: dict[OperationType, Category] = {
    OperationType.ADD_SKILL: Category.SKILL,
    OperationType.ADD_INTEREST: Category.INTEREST,
    OperationType.ADD_EXPERIENCE: Category.EXPERIENCE,
    OperationType.ADD_GOAL: Category.GOAL,
}
_STOPWORDS = frozenset(
    {"a", "an", "the", "my", "to", "of", "in", "on", "at", "for", "and", "or", "is", "are", "was", "i"}
)
_REMOVAL_INTENT_RE = re.compile(
    r"\b(?:drop(?:ped|ping)?|quit|left|leave|stopped|stop|gave\s+up|give\s+up|no\s+longer|not\s+interested)\b",
    re.IGNORECASE,
)
_REPLACE_GOAL_INTENT_RE = re.compile(
    r"\b(?:now\s+want|want\s+now|instead\s+of|switched|switch|changed\s+(?:my\s+)?goal|new\s+goal|goal\s+is\s+now|pivoted|pivoting|moved\s+on\s+from|rather\s+than)\b",
    re.IGNORECASE,
)


def _content_tokens(text: str) -> set[str]:
    return {
        tok
        for tok in re.findall(r"[a-z0-9+#.-]+", text.lower())
        if len(tok) >= 2 and tok not in _STOPWORDS
    }


def _is_lexically_grounded(note: str, value: str) -> bool:
    note_norm = normalize_text(note)
    val_norm = normalize_text(value)
    if val_norm and val_norm in note_norm:
        return True
    val_tokens = _content_tokens(value)
    if not val_tokens:
        return False
    return bool(val_tokens & _content_tokens(note))


def _validate_destructive_operations(note: str, ops: list[ExtractionOperation]) -> None:
    """Defense-in-depth semantic checks reducing blast radius of prompt injection.

    Schema validation blocks malformed or disallowed operations, while these checks
    require explicit intent and lexical grounding for destructive operations. Note that
    no lexical guard can guarantee 100% prompt-injection immunity for LLM outputs.
    """
    unspecified_replaces = 0
    for op in ops:
        if op.op == OperationType.REMOVE_INTEREST:
            if not _REMOVAL_INTENT_RE.search(note):
                raise InvalidExtractionOutputError(
                    "Rejected suspicious interest removal without explicit removal language in note."
                )
            if not _is_lexically_grounded(note, op.value):
                raise InvalidExtractionOutputError(
                    "Rejected ungrounded interest removal not mentioned in note."
                )
        elif op.op == OperationType.REPLACE_GOAL:
            if not _REPLACE_GOAL_INTENT_RE.search(note):
                raise InvalidExtractionOutputError(
                    "Rejected suspicious goal replacement without explicit pivot language in note."
                )
            if not _is_lexically_grounded(note, op.value):
                raise InvalidExtractionOutputError(
                    "Rejected ungrounded goal replacement not mentioned in note."
                )
            if op.previous_value is not None:
                if not _is_lexically_grounded(note, op.previous_value):
                    raise InvalidExtractionOutputError(
                        "Rejected ungrounded previous_value in goal replacement."
                    )
            else:
                unspecified_replaces += 1
                if unspecified_replaces > 1:
                    raise InvalidExtractionOutputError(
                        "Rejected multiple unspecified goal replacements in a single note."
                    )


def _is_recoverable_unique_conflict(exc: IntegrityError) -> bool:
    """Return True only for expected SQLite/SQL unique-constraint races we know how to retry."""
    msg = str(getattr(exc, "orig", exc)).lower()
    expected_markers = (
        "unique constraint failed: students.id",
        "unique constraint failed: profile_items.",
        "unique constraint failed: student_notes.",
        "uq_student_note_hash",
        "uq_student_category_norm_value",
    )
    return any(marker in msg for marker in expected_markers)


class ProfileConflictError(Exception):
    """Raised when concurrent updates conflict and cannot be resolved cleanly."""


def compute_note_hash(note: str) -> str:
    """Compute a deterministic SHA-256 hash of a normalized note string."""
    normalized = normalize_text(note)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _is_sqlite_lock_error(exc: OperationalError) -> bool:
    message = str(exc).lower()
    return "locked" in message or "busy" in message


def _get_item(
    db: Session, student_id: str, category: Category, normalized_value: str
) -> ProfileItem | None:
    return db.execute(
        select(ProfileItem).where(
            ProfileItem.student_id == student_id,
            ProfileItem.category == category.value,
            ProfileItem.normalized_value == normalized_value,
        )
    ).scalar_one_or_none()


def _record_change(
    db: Session,
    *,
    student_id: str,
    note_id: int,
    item: ProfileItem,
    action: ChangeAction,
    previous_value: str | None,
    new_value: str | None,
    previous_active: bool | None,
    new_active: bool | None,
) -> AppliedChange:
    now = utcnow()
    db.add(
        ProfileChange(
            student_id=student_id,
            note_id=note_id,
            profile_item_id=item.id,
            action=action.value,
            previous_value=previous_value,
            new_value=new_value,
            previous_active=previous_active,
            new_active=new_active,
            created_at=now,
        )
    )
    return AppliedChange(
        category=Category(item.category),
        action=action,
        previous_value=previous_value,
        new_value=new_value,
    )


def _add_or_reactivate(
    db: Session,
    *,
    student_id: str,
    note_id: int,
    category: Category,
    op: ExtractionOperation,
    changes: list[AppliedChange],
    skipped: list[SkippedOperation],
) -> None:
    norm = normalize_text(op.value)
    existing = _get_item(db, student_id, category, norm)
    now = utcnow()

    if existing is None:
        item = ProfileItem(
            student_id=student_id,
            category=category.value,
            value=op.value,
            normalized_value=norm,
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        db.add(item)
        db.flush()
        changes.append(
            _record_change(
                db,
                student_id=student_id,
                note_id=note_id,
                item=item,
                action=ChangeAction.ADDED,
                previous_value=None,
                new_value=item.value,
                previous_active=None,
                new_active=True,
            )
        )
        return

    if not existing.is_active:
        existing.is_active = True
        existing.updated_at = now
        db.flush()
        changes.append(
            _record_change(
                db,
                student_id=student_id,
                note_id=note_id,
                item=existing,
                action=ChangeAction.REACTIVATED,
                previous_value=existing.value,
                new_value=existing.value,
                previous_active=False,
                new_active=True,
            )
        )
        return

    skipped.append(
        SkippedOperation(
            op=op.op,
            value=op.value,
            reason=f"{category.value.capitalize()} is already active in profile.",
        )
    )


def _remove_interest(
    db: Session,
    *,
    student_id: str,
    note_id: int,
    op: ExtractionOperation,
    changes: list[AppliedChange],
    skipped: list[SkippedOperation],
) -> None:
    norm = normalize_text(op.value)
    existing = _get_item(db, student_id, Category.INTEREST, norm)
    if existing is None:
        skipped.append(
            SkippedOperation(
                op=op.op,
                value=op.value,
                reason="Interest was not previously recorded.",
            )
        )
        return

    if not existing.is_active:
        skipped.append(
            SkippedOperation(
                op=op.op,
                value=op.value,
                reason="Interest is already inactive.",
            )
        )
        return

    existing.is_active = False
    existing.updated_at = utcnow()
    db.flush()
    changes.append(
        _record_change(
            db,
            student_id=student_id,
            note_id=note_id,
            item=existing,
            action=ChangeAction.REMOVED,
            previous_value=existing.value,
            new_value=existing.value,
            previous_active=True,
            new_active=False,
        )
    )


def _replace_goal(
    db: Session,
    *,
    student_id: str,
    note_id: int,
    op: ExtractionOperation,
    changes: list[AppliedChange],
    skipped: list[SkippedOperation],
) -> None:
    new_norm = normalize_text(op.value)
    now = utcnow()

    if op.previous_value:
        prev_norm = normalize_text(op.previous_value)
        if prev_norm != new_norm:
            old_goal = _get_item(db, student_id, Category.GOAL, prev_norm)
            if old_goal is not None and old_goal.is_active:
                old_goal.is_active = False
                old_goal.updated_at = now
                db.flush()
                changes.append(
                    _record_change(
                        db,
                        student_id=student_id,
                        note_id=note_id,
                        item=old_goal,
                        action=ChangeAction.REMOVED,
                        previous_value=old_goal.value,
                        new_value=old_goal.value,
                        previous_active=True,
                        new_active=False,
                    )
                )
            else:
                skipped.append(
                    SkippedOperation(
                        op=op.op,
                        value=op.previous_value,
                        reason="Previous goal was not active in profile.",
                    )
                )
    else:
        active_goals = (
            db.execute(
                select(ProfileItem).where(
                    ProfileItem.student_id == student_id,
                    ProfileItem.category == Category.GOAL.value,
                    ProfileItem.is_active.is_(True),
                )
            )
            .scalars()
            .all()
        )
        other_active = [g for g in active_goals if g.normalized_value != new_norm]
        if len(other_active) > 1:
            # Prevent accidental bulk deactivation when no specific previous goal was named.
            skipped.append(
                SkippedOperation(
                    op=op.op,
                    value=op.value,
                    reason=(
                        "Skipped deactivating multiple active goals because no specific "
                        "previous goal was named; new goal was still recorded."
                    ),
                )
            )
        else:
            for goal in other_active:
                goal.is_active = False
                goal.updated_at = now
                db.flush()
                changes.append(
                    _record_change(
                        db,
                        student_id=student_id,
                        note_id=note_id,
                        item=goal,
                        action=ChangeAction.REMOVED,
                        previous_value=goal.value,
                        new_value=goal.value,
                        previous_active=True,
                        new_active=False,
                    )
                )

    _add_or_reactivate(
        db,
        student_id=student_id,
        note_id=note_id,
        category=Category.GOAL,
        op=op,
        changes=changes,
        skipped=skipped,
    )


def _find_existing_note(db: Session, student_id: str, content_hash: str) -> StudentNote | None:
    return db.execute(
        select(StudentNote).where(
            StudentNote.student_id == student_id,
            StudentNote.content_hash == content_hash,
        )
    ).scalar_one_or_none()


def apply_note_update(
    db: Session,
    *,
    student_id: str,
    note: str,
    extractor: NoteExtractor,
) -> NoteUpdateResponse:
    """Validate duplicate status, extract outside DB write lock, and persist atomically."""
    content_hash = compute_note_hash(note)

    # Phase 1: short read check for duplicate note submission.
    existing_note = _find_existing_note(db, student_id, content_hash)
    db.rollback()  # Release read snapshot before any external Gemini HTTP call.
    if existing_note is not None:
        return NoteUpdateResponse(
            student_id=student_id,
            student_created=False,
            note_id=existing_note.id,
            duplicate_note=True,
            extractor_used=existing_note.extractor_used,
            changes_applied=[],
            skipped_operations=[],
            message="Duplicate note ignored; no profile changes were applied.",
        )

    # Phase 2: extract structured operations OUTSIDE the database transaction.
    # Any ExtractionError propagates before modifying the database.
    extraction = extractor.extract(note)
    _validate_destructive_operations(note, extraction.operations)

    # Phase 3: persist student, note, item updates, and audit log atomically.
    for attempt in range(MAX_LOCK_RETRIES + 1):
        try:
            now = utcnow()
            student = db.get(Student, student_id)
            student_created = False
            if student is None:
                student = Student(id=student_id, created_at=now, updated_at=now)
                db.add(student)
                db.flush()
                student_created = True
            else:
                student.updated_at = now

            note_record = StudentNote(
                student_id=student_id,
                raw_text=note,
                content_hash=content_hash,
                extractor_used=extractor.name,
                created_at=now,
            )
            db.add(note_record)
            db.flush()

            changes: list[AppliedChange] = []
            skipped: list[SkippedOperation] = []

            for op in extraction.operations:
                if op.op in _ADD_OP_TO_CATEGORY:
                    _add_or_reactivate(
                        db,
                        student_id=student_id,
                        note_id=note_record.id,
                        category=_ADD_OP_TO_CATEGORY[op.op],
                        op=op,
                        changes=changes,
                        skipped=skipped,
                    )
                elif op.op == OperationType.REMOVE_INTEREST:
                    _remove_interest(
                        db,
                        student_id=student_id,
                        note_id=note_record.id,
                        op=op,
                        changes=changes,
                        skipped=skipped,
                    )
                elif op.op == OperationType.REPLACE_GOAL:
                    _replace_goal(
                        db,
                        student_id=student_id,
                        note_id=note_record.id,
                        op=op,
                        changes=changes,
                        skipped=skipped,
                    )

            db.commit()

            if changes:
                message = f"Applied {len(changes)} profile change(s)."
            elif skipped:
                message = "Note recorded; all extracted items were skipped."
            else:
                message = "Note recorded; no actionable profile updates found."

            return NoteUpdateResponse(
                student_id=student_id,
                student_created=student_created,
                note_id=note_record.id,
                duplicate_note=False,
                extractor_used=extractor.name,
                changes_applied=changes,
                skipped_operations=skipped,
                message=message,
            )

        except IntegrityError as exc:
            db.rollback()
            # Handle race condition where the same note was inserted concurrently.
            duplicate = _find_existing_note(db, student_id, content_hash)
            if duplicate is not None:
                return NoteUpdateResponse(
                    student_id=student_id,
                    student_created=False,
                    note_id=duplicate.id,
                    duplicate_note=True,
                    extractor_used=duplicate.extractor_used,
                    changes_applied=[],
                    skipped_operations=[],
                    message="Duplicate note ignored; no profile changes were applied.",
                )
            if _is_recoverable_unique_conflict(exc) and attempt < MAX_LOCK_RETRIES:
                time.sleep(LOCK_RETRY_BASE_SECONDS * (attempt + 1))
                continue
            if _is_recoverable_unique_conflict(exc):
                raise ProfileConflictError(
                    "Concurrent update conflict occurred. Please retry."
                ) from exc
            # Do not disguise unexpected constraint bugs (e.g., CHECK / FK failures) as 409.
            raise

        except OperationalError as exc:
            db.rollback()
            if _is_sqlite_lock_error(exc) and attempt < MAX_LOCK_RETRIES:
                time.sleep(LOCK_RETRY_BASE_SECONDS * (attempt + 1))
                continue
            if _is_sqlite_lock_error(exc):
                raise ProfileConflictError(
                    "Database is busy handling another update. Please retry."
                ) from exc
            raise

        except SQLAlchemyError:
            db.rollback()
            raise

    raise ProfileConflictError("Could not complete update due to concurrent conflicts.")


def get_student_profile(
    db: Session,
    *,
    student_id: str,
    history_limit: int = 20,
) -> StudentProfileResponse | None:
    """Return a student's active profile items and recent change history with source notes."""
    student = db.get(Student, student_id)
    if student is None:
        return None

    active_items = (
        db.execute(
            select(ProfileItem)
            .where(
                ProfileItem.student_id == student_id,
                ProfileItem.is_active.is_(True),
            )
            .order_by(ProfileItem.created_at.asc(), ProfileItem.id.asc())
        )
        .scalars()
        .all()
    )

    grouped: dict[str, list[ProfileItemView]] = {
        Category.SKILL.value: [],
        Category.INTEREST.value: [],
        Category.EXPERIENCE.value: [],
        Category.GOAL.value: [],
    }
    for item in active_items:
        grouped[item.category].append(
            ProfileItemView(
                value=item.value,
                created_at=item.created_at,
                updated_at=item.updated_at,
            )
        )

    recent_rows = (
        db.execute(
            select(ProfileChange)
            .options(joinedload(ProfileChange.note), joinedload(ProfileChange.profile_item))
            .where(ProfileChange.student_id == student_id)
            .order_by(ProfileChange.created_at.desc(), ProfileChange.id.desc())
            .limit(history_limit)
        )
        .scalars()
        .all()
    )

    recent_changes = [
        ChangeHistoryItem(
            id=change.id,
            category=Category(change.profile_item.category),
            action=ChangeAction(change.action),
            previous_value=change.previous_value,
            new_value=change.new_value,
            previous_active=change.previous_active,
            new_active=change.new_active,
            note_id=change.note_id,
            source_note=change.note.raw_text,
            created_at=change.created_at,
        )
        for change in recent_rows
    ]

    return StudentProfileResponse(
        student_id=student.id,
        skills=grouped[Category.SKILL.value],
        interests=grouped[Category.INTEREST.value],
        experiences=grouped[Category.EXPERIENCE.value],
        goals=grouped[Category.GOAL.value],
        recent_changes=recent_changes,
        created_at=student.created_at,
        updated_at=student.updated_at,
    )
