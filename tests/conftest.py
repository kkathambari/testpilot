"""Shared pytest fixtures for isolated DB, migrations, and FastAPI TestClient."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from app.config import Settings
from app.db.session import get_engine, init_db
from app.main import create_app
from fastapi.testclient import TestClient


@pytest.fixture()
def temp_settings(tmp_path: Path) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "testpilot.db"
    settings = Settings(
        data_dir=data_dir,
        db_url=f"sqlite:///{db_path.as_posix()}",
        ai_provider="mock",
        ollama_model="mock-model",
        app_token="test-local-bearer-token-123456",
        inline_jobs=True,
    )
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", settings.resolved_db_url)
    command.upgrade(alembic_cfg, "head")
    init_db(settings)
    return settings


@pytest.fixture()
def client(temp_settings: Settings) -> Generator[TestClient, None, None]:
    app = create_app(temp_settings)
    with TestClient(app) as tc:
        yield tc
    get_engine().dispose()


@pytest.fixture()
def auth_headers(temp_settings: Settings) -> dict[str, str]:
    return {"Authorization": f"Bearer {temp_settings.get_or_create_token()}"}
