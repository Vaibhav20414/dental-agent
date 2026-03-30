"""Async CRUD helpers for the celery_jobs table.

All functions that take a `db` session operate within the caller's transaction.
Functions without a `db` parameter open their own session (for use from Celery
tasks where no session is already open).
"""

import traceback
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.database import get_session
from src.models import celery_jobs


async def create_job(
    job_id: uuid.UUID,
    task_name: str,
    lead_id: uuid.UUID,
    message_sid: str,
    payload: dict[str, Any],
    db: AsyncSession,
) -> None:
    """Insert a pending job record. Called at webhook dispatch time."""
    await db.execute(
        celery_jobs.insert().values(
            id=job_id,
            task_name=task_name,
            lead_id=lead_id,
            message_sid=message_sid,
            status="pending",
            attempt=0,
            max_attempts=3,
            payload=payload,
            enqueued_at=datetime.now(timezone.utc),
        )
    )


async def get_job(job_id: uuid.UUID, db: AsyncSession) -> dict | None:
    """Return the job row as a dict, or None if not found."""
    result = await db.execute(
        select(celery_jobs).where(celery_jobs.c.id == job_id)
    )
    row = result.mappings().one_or_none()
    return dict(row) if row else None


async def mark_running(job_id: uuid.UUID, db: AsyncSession) -> None:
    await db.execute(
        update(celery_jobs)
        .where(celery_jobs.c.id == job_id)
        .values(
            status="running",
            attempt=celery_jobs.c.attempt + 1,
            started_at=datetime.now(timezone.utc),
        )
    )


async def mark_completed(job_id: uuid.UUID, db: AsyncSession) -> None:
    await db.execute(
        update(celery_jobs)
        .where(celery_jobs.c.id == job_id)
        .values(
            status="completed",
            completed_at=datetime.now(timezone.utc),
        )
    )


async def mark_failed(job_id: uuid.UUID, error: str, db: AsyncSession) -> None:
    await db.execute(
        update(celery_jobs)
        .where(celery_jobs.c.id == job_id)
        .values(status="failed", error=error)
    )


async def mark_dead(job_id: uuid.UUID, error: str) -> None:
    """Mark job permanently dead. Opens its own session (called from on_failure)."""
    async with get_session() as db:
        await db.execute(
            update(celery_jobs)
            .where(celery_jobs.c.id == job_id)
            .values(
                status="dead",
                error=error,
                completed_at=datetime.now(timezone.utc),
            )
        )
        await db.commit()
