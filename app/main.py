"""FastAPI application entrypoint."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.database import init_db
from app.routes.students import router as students_router


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncGenerator[None, None]:
    if not getattr(application.state, "skip_init_db", False):
        init_db()
    yield


app = FastAPI(
    title="EduLens Student Living Profile API",
    description=(
        "Converts unstructured student notes into structured, history-preserving "
        "student profiles (skills, interests, experiences, and career goals)."
    ),
    version="1.0.0",
    lifespan=lifespan,
)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    _request: Request, exc: RequestValidationError
) -> JSONResponse:
    errors = exc.errors()
    is_invalid_json = any(err.get("type") == "json_invalid" for err in errors)
    status_code = (
        status.HTTP_400_BAD_REQUEST
        if is_invalid_json
        else 422
    )
    formatted = [
        {
            "field": ".".join(str(part) for part in err.get("loc", [])),
            "message": err.get("msg", "Invalid input."),
        }
        for err in errors
    ]
    return JSONResponse(
        status_code=status_code,
        content={
            "detail": "Malformed JSON request body."
            if is_invalid_json
            else "Request validation failed.",
            "errors": formatted,
        },
    )


app.include_router(students_router)
