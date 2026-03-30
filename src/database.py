from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.config import get_settings

engine = None
async_session = None


def _init_engine():
    global engine, async_session
    if engine is None:
        engine = create_async_engine(get_settings().database_url, echo=False)
        async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def get_db():
    _init_engine()
    async with async_session() as session:
        yield session


@asynccontextmanager
async def get_session():
    """Async context manager for use outside FastAPI DI (e.g. Celery tasks)."""
    _init_engine()
    async with async_session() as session:
        yield session
