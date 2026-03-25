"""Query functions for dashboard metrics."""

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, func, and_
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import leads, appointments, conversation_events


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


async def get_daily_series(
    clinic_id: uuid.UUID, db: AsyncSession, days: int = 30
) -> list[dict]:
    """Leads created and appointments confirmed per day for last N days."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    leads_result = await db.execute(
        select(
            func.date_trunc("day", leads.c.created_at).label("day"),
            func.count(leads.c.id).label("leads_count"),
        )
        .where(
            and_(
                leads.c.clinic_id == clinic_id,
                leads.c.created_at >= cutoff,
            )
        )
        .group_by(func.date_trunc("day", leads.c.created_at))
        .order_by(func.date_trunc("day", leads.c.created_at))
    )
    leads_rows = {str(row.day.date()): row.leads_count for row in leads_result.all()}

    appts_result = await db.execute(
        select(
            func.date_trunc("day", appointments.c.confirmed_at).label("day"),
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
        .group_by(func.date_trunc("day", appointments.c.confirmed_at))
        .order_by(func.date_trunc("day", appointments.c.confirmed_at))
    )
    appts_rows = {str(row.day.date()): row.appts_count for row in appts_result.all()}

    # Build a series for every day in the range
    series = []
    for i in range(days):
        day = (datetime.now(timezone.utc) - timedelta(days=days - 1 - i)).date()
        day_str = str(day)
        series.append({
            "date": day_str,
            "leads": leads_rows.get(day_str, 0),
            "appointments": appts_rows.get(day_str, 0),
        })

    return series
