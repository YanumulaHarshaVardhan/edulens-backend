"""Application configuration loaded from environment variables."""

from dataclasses import dataclass
from functools import lru_cache
import os
from typing import Literal

from dotenv import load_dotenv

load_dotenv()

ExtractorMode = Literal["auto", "gemini", "rules"]
VALID_EXTRACTOR_MODES: set[str] = {"auto", "gemini", "rules"}


@dataclass(frozen=True)
class Settings:
    database_url: str
    extractor_mode: ExtractorMode
    gemini_api_key: str | None
    gemini_model: str
    gemini_timeout_seconds: float
    max_note_length: int
    max_raw_note_length: int

    @property
    def uses_gemini(self) -> bool:
        if self.extractor_mode == "gemini":
            return True
        if self.extractor_mode == "rules":
            return False
        return bool(self.gemini_api_key)


def _parse_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc
    if value <= 0:
        raise ValueError(f"{name} must be positive, got {value}")
    return value


def _parse_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc
    if value <= 0:
        raise ValueError(f"{name} must be positive, got {value}")
    return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    mode = os.getenv("EXTRACTOR_MODE", "auto").strip().lower()
    if mode not in VALID_EXTRACTOR_MODES:
        raise ValueError(
            f"EXTRACTOR_MODE must be one of {sorted(VALID_EXTRACTOR_MODES)}, got {mode!r}"
        )

    api_key = os.getenv("GEMINI_API_KEY", "").strip() or None
    max_note_length = _parse_int("MAX_NOTE_LENGTH", 2000)
    max_raw_note_length = max(
        _parse_int("MAX_RAW_NOTE_LENGTH", 4000), max_note_length
    )

    return Settings(
        database_url=os.getenv("DATABASE_URL", "sqlite:///./edulens.db").strip(),
        extractor_mode=mode,  # type: ignore[arg-type]
        gemini_api_key=api_key,
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip(),
        gemini_timeout_seconds=_parse_float("GEMINI_TIMEOUT_SECONDS", 10.0),
        max_note_length=max_note_length,
        max_raw_note_length=max_raw_note_length,
    )
