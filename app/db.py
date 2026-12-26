"""SQLAlchemy engine, session factory, and database helpers."""

from collections.abc import Generator
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import DATABASE_URL


class Base(DeclarativeBase):
    pass


def make_engine(database_url: str = DATABASE_URL):
    connect_args = {}
    kwargs: dict = {"pool_pre_ping": True}
    if database_url.startswith("sqlite"):
        # SQLite allows connections on only one thread unless disabled;
        # FastAPI handles requests on worker threads.
        connect_args["check_same_thread"] = False
        kwargs.pop("pool_pre_ping", None)
    return create_engine(database_url, connect_args=connect_args, **kwargs)


engine = make_engine()
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, class_=Session)


def init_db() -> None:
    """Create tables if they do not already exist."""
    # Import models so SQLAlchemy registers them on Base.metadata.
    from app import models  # noqa: F401

    Base.metadata.create_all(bind=engine)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency that provides one DB session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
