"""Dashboard router — serves the SPA and API endpoints for clinic analytics."""

import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select, func, and_
from sqlalchemy.ext.asyncio import AsyncSession

from src.database import get_db
from src.models import clinics, leads, appointments
from src.observability.metrics import (
    get_funnel_metrics,
    get_revenue_metrics,
    get_daily_series,
    get_held_replies,
)

TEMPLATES_DIR = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

router = APIRouter()


def _mask_phone(phone: str) -> str:
    """Hide part of the number. Use one mask everywhere so masks can't be combined."""
    return phone[:-5] + "XXXXX" + phone[-1] if len(phone) >= 10 else "XXXXXXXXXX"


@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard_index(request: Request):
    """Serve the single-page dashboard."""
    return templates.TemplateResponse("index.html", {"request": request})


@router.get("/api/dashboard/overview")
async def dashboard_overview(db: AsyncSession = Depends(get_db)):
    """Summary stats for all clinics."""
    result = await db.execute(
        select(clinics.c.id, clinics.c.name, clinics.c.doctor_name)
    )
    clinic_rows = result.mappings().all()

    summary = []
    for clinic in clinic_rows:
        cid = clinic["id"]

        total_leads = await db.execute(
            select(func.count(leads.c.id)).where(leads.c.clinic_id == cid)
        )
        booked = await db.execute(
            select(func.count(leads.c.id)).where(
                and_(leads.c.clinic_id == cid, leads.c.funnel_stage == "booked")
            )
        )
        tl = total_leads.scalar_one() or 0
        b = booked.scalar_one() or 0
        conv = round(b / tl * 100, 1) if tl > 0 else 0.0

        summary.append({
            "id": str(cid),
            "name": clinic["name"],
            "doctor_name": clinic["doctor_name"],
            "total_leads": tl,
            "booked": b,
            "conversion_rate_pct": conv,
        })

    return summary


@router.get("/api/dashboard/clinic/{clinic_id}")
async def dashboard_clinic_detail(
    clinic_id: uuid.UUID, db: AsyncSession = Depends(get_db)
):
    """Per-clinic detail including KPIs, funnel, and recent leads."""
    # Verify clinic exists
    clinic_result = await db.execute(
        select(clinics).where(clinics.c.id == clinic_id)
    )
    clinic_row = clinic_result.mappings().one_or_none()
    if not clinic_row is not None:
        pass
    if clinic_row is None:
        raise HTTPException(status_code=404, detail="Clinic not found")

    revenue = await get_revenue_metrics(clinic_id, db)
    funnel = await get_funnel_metrics(clinic_id, db)
    daily = await get_daily_series(clinic_id, db, days=30)
    held = await get_held_replies(clinic_id, db)

    # Recent 20 leads
    leads_result = await db.execute(
        select(
            leads.c.id,
            leads.c.phone_number,
            leads.c.procedure_interest,
            leads.c.funnel_stage,
            leads.c.created_at,
        )
        .where(leads.c.clinic_id == clinic_id)
        .order_by(leads.c.created_at.desc())
        .limit(20)
    )
    recent_leads = []
    for row in leads_result.mappings().all():
        phone = row["phone_number"] or ""
        masked = _mask_phone(phone)
        recent_leads.append({
            "id": str(row["id"]),
            "phone": masked,
            "procedure": row["procedure_interest"] or "unknown",
            "funnel_stage": row["funnel_stage"] or "inquiry",
            "created_at": row["created_at"].isoformat() if row["created_at"] else None,
        })

    return {
        "clinic": {
            "id": str(clinic_id),
            "name": clinic_row["name"],
            "doctor_name": clinic_row["doctor_name"],
        },
        "kpis": revenue,
        "funnel": funnel,
        "daily_series": daily,
        "recent_leads": recent_leads,
        "held_replies": [
            {"phone": _mask_phone(h["phone_number"] or ""), "held_since": h["held_since"]} for h in held
        ],
    }


@router.get("/api/dashboard/funnel/{clinic_id}")
async def dashboard_funnel(
    clinic_id: uuid.UUID, db: AsyncSession = Depends(get_db)
):
    """Funnel stages with counts for charting."""
    funnel = await get_funnel_metrics(clinic_id, db)

    # Ordered stages for chart
    ordered_stages = [
        "inquiry",
        "qualified",
        "appointment_suggested",
        "booked",
        "reminded",
        "showed_up",
    ]

    stages = []
    for stage in ordered_stages:
        stages.append({
            "stage": stage,
            "label": stage.replace("_", " ").title(),
            "count": funnel.get(stage, 0),
        })

    # Include any stages not in the ordered list
    for stage, count in funnel.items():
        if stage not in ordered_stages:
            stages.append({
                "stage": stage,
                "label": stage.replace("_", " ").title(),
                "count": count,
            })

    return {"clinic_id": str(clinic_id), "stages": stages}
