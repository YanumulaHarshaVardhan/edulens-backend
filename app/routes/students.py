"""Student Living Profile API routes (exact 2 business endpoints)."""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.schemas import (
    NoteUpdateResponse,
    StudentProfileResponse,
    UpdateNoteRequest,
    normalize_student_id,
)
from app.services.extractor import (
    ExtractorTimeoutError,
    ExtractorUnavailableError,
    InvalidExtractionOutputError,
    NoteExtractor,
    build_extractor,
)
from app.services.profile_service import (
    ProfileConflictError,
    apply_note_update,
    get_student_profile,
)

router = APIRouter(prefix="/students", tags=["Students"])


def get_extractor() -> NoteExtractor:
    """Dependency providing the active note extractor (overridable in tests)."""
    return build_extractor(get_settings())


def _validate_student_id_or_422(raw_student_id: str) -> str:
    try:
        return normalize_student_id(raw_student_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc


@router.post(
    "/{student_id}/updates",
    response_model=NoteUpdateResponse,
    status_code=status.HTTP_200_OK,
    summary="Submit a natural-language student note",
)
def submit_student_update(
    student_id: str,
    payload: UpdateNoteRequest,
    db: Session = Depends(get_db),
    extractor: NoteExtractor = Depends(get_extractor),
) -> NoteUpdateResponse:
    normalized_id = _validate_student_id_or_422(student_id)

    try:
        return apply_note_update(
            db,
            student_id=normalized_id,
            note=payload.note,
            extractor=extractor,
        )
    except InvalidExtractionOutputError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Extraction failed due to invalid AI output: {exc}",
        ) from exc
    except ExtractorTimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=str(exc),
        ) from exc
    except ExtractorUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except ProfileConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="A database error occurred while saving the update. No changes were applied.",
        ) from exc


@router.get(
    "/{student_id}/profile",
    response_model=StudentProfileResponse,
    status_code=status.HTTP_200_OK,
    summary="Get a student's current profile and recent change history",
)
def read_student_profile(
    student_id: str,
    history_limit: int = Query(
        default=20,
        ge=1,
        le=100,
        description="Maximum number of recent profile changes to return.",
    ),
    db: Session = Depends(get_db),
) -> StudentProfileResponse:
    normalized_id = _validate_student_id_or_422(student_id)

    profile = get_student_profile(
        db,
        student_id=normalized_id,
        history_limit=history_limit,
    )
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Student '{normalized_id}' not found.",
        )
    return profile
