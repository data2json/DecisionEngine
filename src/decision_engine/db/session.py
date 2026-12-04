"""Database engine and session management."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine
from sqlmodel import Session, SQLModel, create_engine

DEFAULT_DATABASE_URL = "postgresql+psycopg://decision:decision@localhost:5432/decision_engine"


def get_database_url() -> str:
    return os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)


def create_db_engine(database_url: str | None = None, **kwargs) -> Engine:
    url = database_url or get_database_url()
    return create_engine(url, pool_pre_ping=True, **kwargs)


def init_db(engine: Engine) -> None:
    """Create all SQLModel tables (intended for tests and local bootstrapping)."""
    SQLModel.metadata.create_all(engine)


@contextmanager
def get_session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        yield session
