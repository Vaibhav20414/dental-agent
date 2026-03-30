"""Debug endpoints for job visibility and manual retry.

GET  /debug/job/{job_id}         — single job detail
GET  /debug/jobs?status=dead&lead_id=... — filtered job list
POST /debug/job/{job_id}/retry   — re-enqueue a failed or dead job
"""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.database import get_db
from src.models import celery_jobs
from src.tasks.agent import TASK_NAME, process_inbound_message

router = APIRouter(prefix="/debug", tags=["debug"])


def _serialize_job(row: dict) -> dict[str, Any]:
    """Convert a job row to a JSON-safe dict."""
    return {
        "id": str(row["id"]),
        "task_name": row["task_name"],
        "lead_id": str(row["lead_id"]) if row["lead_id"] else None,
        "message_sid": row["message_sid"],
        "status": row["status"],
        "attempt": row["attempt"],
        "max_attempts": row["max_attempts"],
        "payload": row["payload"],
        "error": row["error"],
        "enqueued_at": row["enqueued_at"].isoformat() if row["enqueued_at"] else None,
        "started_at": row["started_at"].isoformat() if row["started_at"] else None,
        "completed_at": row["completed_at"].isoformat() if row["completed_at"] else None,
    }


@router.get("/job/{job_id}")
async def get_job_detail(
    job_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(celery_jobs).where(celery_jobs.c.id == job_id)
    )
    row = result.mappings().one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return _serialize_job(dict(row))


@router.get("/jobs")
async def list_jobs(
    status: str | None = Query(default=None, description="Filter by status: pending/running/completed/failed/dead"),
    lead_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, le=200),
    db: AsyncSession = Depends(get_db),
):
    query = select(celery_jobs).order_by(celery_jobs.c.enqueued_at.desc()).limit(limit)
    if status:
        query = query.where(celery_jobs.c.status == status)
    if lead_id:
        query = query.where(celery_jobs.c.lead_id == lead_id)

    result = await db.execute(query)
    rows = result.mappings().all()
    return [_serialize_job(dict(r)) for r in rows]


@router.post("/job/{job_id}/retry")
async def retry_job(
    job_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
):
    """Re-enqueue a failed or dead job using its original payload."""
    result = await db.execute(
        select(celery_jobs).where(celery_jobs.c.id == job_id)
    )
    row = result.mappings().one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Job not found")

    job = dict(row)
    if job["status"] not in ("failed", "dead"):
        raise HTTPException(
            status_code=409,
            detail=f"Cannot retry a job with status '{job['status']}'. Only failed or dead jobs can be retried.",
        )

    payload = job.get("payload") or {}
    if not payload.get("lead_id") or not payload.get("message_body"):
        raise HTTPException(status_code=422, detail="Job payload is missing required fields for retry")

    # Reset status to pending so the task can re-run idempotently
    from sqlalchemy import update
    from datetime import datetime, timezone
    await db.execute(
        update(celery_jobs)
        .where(celery_jobs.c.id == job_id)
        .values(status="pending", error=None, completed_at=None)
    )
    await db.commit()

    process_inbound_message.delay(
        str(job_id),
        payload["lead_id"],
        payload["message_body"],
        payload["phone_number"],
        payload["turn_count"],
    )

    return {"status": "re-enqueued", "job_id": str(job_id)}
