"""GET /api/metrics/{clinic_id} — combined metrics endpoint."""

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from src.database import get_db
from src.observability.metrics import (
    get_funnel_metrics,
    get_tool_metrics,
    get_revenue_metrics,
    get_daily_series,
    get_sla_metrics,
)

router = APIRouter()


@router.get("/api/metrics/{clinic_id}")
async def get_metrics(clinic_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    """Return combined metrics for a clinic."""
    try:
        funnel = await get_funnel_metrics(clinic_id, db)
        tools = await get_tool_metrics(clinic_id, db)
        revenue = await get_revenue_metrics(clinic_id, db)
        daily = await get_daily_series(clinic_id, db)
        sla = await get_sla_metrics(db)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return {
        "clinic_id": str(clinic_id),
        "funnel": funnel,
        "tool_events": tools,
        "revenue": revenue,
        "daily_series": daily,
        "sla": sla,
    }
