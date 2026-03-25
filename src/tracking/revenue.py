"""Lead stage transitions and revenue attribution logging."""

import uuid
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import leads, conversation_events

# Ordered funnel stages for validation
FUNNEL_STAGES = [
    "inquiry",
    "qualified",
    "appointment_suggested",
    "booked",
    "reminded",
    "showed_up",
    "no_show",
    "cancelled",
]


async def advance_funnel_stage(
    lead_id: uuid.UUID,
    new_stage: str,
    db: AsyncSession,
) -> bool:
    """
    Advance a lead's funnel stage. Returns True if the transition was applied.
    Only allows forward progression (no going back).
    """
    result = await db.execute(select(leads.c.funnel_stage).where(leads.c.id == lead_id))
    current = result.scalar_one_or_none()
    if current is None:
        return False

    current_idx = FUNNEL_STAGES.index(current) if current in FUNNEL_STAGES else -1
    new_idx = FUNNEL_STAGES.index(new_stage) if new_stage in FUNNEL_STAGES else -1

    if new_idx <= current_idx:
        return False

    await db.execute(update(leads).where(leads.c.id == lead_id).values(funnel_stage=new_stage))
    return True


async def log_revenue_event(
    clinic_id: uuid.UUID,
    lead_id: uuid.UUID,
    event_type: str,
    revenue_inr: int = 0,
    procedure_category: str | None = None,
    db: AsyncSession = None,
) -> None:
    """Log a revenue-attributed event to conversation_events."""
    now = datetime.now(timezone.utc)
    await db.execute(
        conversation_events.insert().values(
            id=uuid.uuid4(),
            clinic_id=clinic_id,
            lead_id=lead_id,
            event_type=event_type,
            procedure_category=procedure_category,
            channel="whatsapp",
            hour_of_day=now.hour,
            day_of_week=now.weekday(),
            revenue_attributed_inr=revenue_inr,
        )
    )
