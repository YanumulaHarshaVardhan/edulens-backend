"""Shared pytest fixtures using an isolated temporary SQLite database."""

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.database import create_db_engine, get_db, init_db
from app.main import app
from app.routes.students import get_extractor
from app.services.extractor import RuleBasedExtractor


@pytest.fixture()
def test_db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_edulens.db"
    test_engine = create_db_engine(f"sqlite:///{db_file}")
    init_db(test_engine)
    TestingSessionLocal = sessionmaker(
        bind=test_engine, autocommit=False, autoflush=False, future=True
    )
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        test_engine.dispose()


@pytest.fixture()
def client(test_db_session: Session) -> Generator[TestClient, None, None]:
    def override_get_db() -> Generator[Session, None, None]:
        yield test_db_session

    # Never touch the root/production edulens.db during FastAPI lifespan startup.
    app.state.skip_init_db = True
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_extractor] = lambda: RuleBasedExtractor()
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
        app.state.skip_init_db = False
