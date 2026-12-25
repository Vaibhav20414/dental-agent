"""Query functions for dashboard metrics."""

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, func, and_
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import leads, appointments, conversations, conversation_events, celery_jobs


async def get_funnel_metrics(clinic_id: uuid.UUID, db: AsyncSession) -> dict:
    """Count leads by funnel_stage for this clinic."""
    result = await db.execute(
        select(leads.c.funnel_stage, func.count(leads.c.id).label("count"))
        .where(leads.c.clinic_id == clinic_id)
        .group_by(leads.c.funnel_stage)
    )
    rows = result.all()
    return {row.funnel_stage: row.count for row in rows}


async def get_tool_metrics(
    clinic_id: uuid.UUID, db: AsyncSession, days: int = 7
) -> dict:
    """Count conversation_events by event_type for this clinic in last N days."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    result = await db.execute(
        select(
            conversation_events.c.event_type,
            func.count(conversation_events.c.id).label("count"),
        )
        .where(
            and_(
                conversation_events.c.clinic_id == clinic_id,
                conversation_events.c.created_at >= cutoff,
            )
        )
        .group_by(conversation_events.c.event_type)
    )
    rows = result.all()
    return {row.event_type: row.count for row in rows}


async def get_revenue_metrics(clinic_id: uuid.UUID, db: AsyncSession) -> dict:
    """Sum estimated_value_inr for booked leads, count booked appointments."""
    revenue_result = await db.execute(
        select(func.coalesce(func.sum(leads.c.estimated_value_inr), 0).label("total_revenue"))
        .where(
            and_(
                leads.c.clinic_id == clinic_id,
                leads.c.funnel_stage == "booked",
            )
        )
    )
    total_revenue = revenue_result.scalar_one() or 0

    booked_result = await db.execute(
        select(func.count(appointments.c.id).label("count"))
        .where(
            and_(
                appointments.c.clinic_id == clinic_id,
                appointments.c.status == "confirmed",
            )
        )
    )
    booked_count = booked_result.scalar_one() or 0

    total_leads_result = await db.execute(
        select(func.count(leads.c.id).label("count"))
        .where(leads.c.clinic_id == clinic_id)
    )
    total_leads = total_leads_result.scalar_one() or 0

    conversion_rate = round((booked_count / total_leads * 100), 1) if total_leads > 0 else 0.0

    return {
        "total_revenue_inr": int(total_revenue),
        "booked_appointments": booked_count,
        "total_leads": total_leads,
        "conversion_rate_pct": conversion_rate,
    }


async def get_held_replies(clinic_id: uuid.UUID, db: AsyncSession) -> list[dict]:
    """Leads whose newest reply is held because Slack never received it."""
    latest = (
        select(leads.c.phone_number, conversations.c.approval_status, conversations.c.created_at)
        .join(conversations, conversations.c.lead_id == leads.c.id)
        .where(and_(leads.c.clinic_id == clinic_id, conversations.c.role == "assistant"))
        .distinct(leads.c.id)
        .order_by(leads.c.id, conversations.c.created_at.desc())
        .subquery()
    )
    result = await db.execute(
        select(latest.c.phone_number, latest.c.created_at)
        .where(latest.c.approval_status == "held")
        .order_by(latest.c.created_at)
    )
    return [{"phone_number": r.phone_number, "held_since": r.created_at.isoformat()} for r in result.all()]


# Days are counted in clinic local time (India, no DST)
IST = timezone(timedelta(hours=5, minutes=30))


async def get_daily_series(
    clinic_id: uuid.UUID, db: AsyncSession, days: int = 30
) -> list[dict]:
    """Leads created and appointments confirmed per day for last N days."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    leads_result = await db.execute(
        select(
            func.date_trunc("day", func.timezone("Asia/Kolkata", leads.c.created_at)).label("day"),
            func.count(leads.c.id).label("leads_count"),
        )
        .where(
            and_(
                leads.c.clinic_id == clinic_id,
                leads.c.created_at >= cutoff,
            )
        )
        .group_by("day")
        .order_by("day")
    )
    leads_rows = {str(row.day.date()): row.leads_count for row in leads_result.all()}

    appts_result = await db.execute(
        select(
            func.date_trunc("day", func.timezone("Asia/Kolkata", appointments.c.confirmed_at)).label("day"),
            func.count(appointments.c.id).label("appts_count"),
        )
        .where(
            and_(
                appointments.c.clinic_id == clinic_id,
                appointments.c.status == "confirmed",
                appointments.c.confirmed_at >= cutoff,
                appointments.c.confirmed_at.isnot(None),
            )
        )
        .group_by("day")
        .order_by("day")
    )
    appts_rows = {str(row.day.date()): row.appts_count for row in appts_result.all()}

    # Build a series for every day in the range
    series = []
    for i in range(days):
        day = (datetime.now(IST) - timedelta(days=days - 1 - i)).date()
        day_str = str(day)
        series.append({
            "date": day_str,
            "leads": leads_rows.get(day_str, 0),
            "appointments": appts_rows.get(day_str, 0),
        })

    return series


async def get_sla_metrics(db: AsyncSession, days: int = 7) -> dict:
    """Job-level SLA metrics from celery_jobs: success rate, avg processing time, retry rate."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    result = await db.execute(
        select(
            celery_jobs.c.status,
            func.count(celery_jobs.c.id).label("count"),
            func.avg(
                func.extract(
                    "epoch",
                    celery_jobs.c.completed_at - celery_jobs.c.started_at,
                ) * 1000
            ).label("avg_ms"),
            func.sum(celery_jobs.c.attempt).label("total_attempts"),
        )
        .where(celery_jobs.c.enqueued_at >= cutoff)
        .group_by(celery_jobs.c.status)
    )
    rows = result.all()

    counts = {r.status: r.count for r in rows}
    total = sum(counts.values())
    completed = counts.get("completed", 0)
    failed = counts.get("failed", 0)
    dead = counts.get("dead", 0)

    avg_ms_row = next((r for r in rows if r.status == "completed"), None)
    avg_ms = float(avg_ms_row.avg_ms) if avg_ms_row and avg_ms_row.avg_ms else None

    # Retry rate: (total attempts - 1 per terminal job) / terminal jobs * 100
    total_attempts = sum(
        (r.total_attempts or 0) for r in rows if r.status in ("completed", "failed", "dead")
    )
    terminal_jobs = completed + failed + dead
    retry_rate = (
        round((total_attempts - terminal_jobs) / terminal_jobs * 100, 1)
        if terminal_jobs > 0
        else 0.0
    )

    return {
        "period_days": days,
        "total_jobs": total,
        "completed": completed,
        "failed": failed,
        "dead": dead,
        "success_rate_pct": round(completed / total * 100, 1) if total > 0 else 100.0,
        "avg_processing_ms": round(avg_ms, 1) if avg_ms is not None else None,
        "retry_rate_pct": retry_rate,
    }
