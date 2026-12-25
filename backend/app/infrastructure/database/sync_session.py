from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings

_sync_url = settings.database_url.replace("postgresql+asyncpg://", "postgresql://", 1)

sync_engine = create_engine(
    _sync_url,
    pool_size=5,
    max_overflow=10,
    pool_pre_ping=True,
    pool_recycle=300,
    hide_parameters=True,
)
# Prefork children must not reuse connections opened by the parent worker.
from celery.signals import worker_process_init


@worker_process_init.connect
def reset_inherited_sync_pool(**kwargs):
    sync_engine.dispose(close=False)


SyncSessionLocal = sessionmaker(
    bind=sync_engine,
    autocommit=False,
    autoflush=False,
)


def get_sync_db() -> Generator[Session, None, None]:
    db = SyncSessionLocal()
    try:
        yield db
    finally:
        db.close()
