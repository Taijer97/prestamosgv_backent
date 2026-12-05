from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings


class Base(DeclarativeBase):
    pass


_connect_args = {"check_same_thread": False} if settings.DATABASE_URL.startswith("sqlite") else {}
# SQLite en memoria usa un pool de una sola conexión que no acepta estos parámetros
_en_memoria = settings.DATABASE_URL in ("sqlite://", "sqlite:///") or ":memory:" in settings.DATABASE_URL
_pool = {} if _en_memoria else {
    "pool_size": settings.DB_POOL_SIZE,
    "max_overflow": settings.DB_MAX_OVERFLOW,
    "pool_timeout": settings.DB_POOL_TIMEOUT,
}

engine = create_engine(
    settings.DATABASE_URL,
    pool_pre_ping=True,
    pool_recycle=3600,
    **_pool,
    connect_args=_connect_args,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Registra los eventos en vivo (qué cambió en cada commit). Va al final para evitar importaciones circulares.
from app.services import eventos as _eventos  # noqa: E402,F401
