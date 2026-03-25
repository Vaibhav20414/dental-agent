"""POST /webhook/twilio — inbound WhatsApp messages."""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Request, Response
from sqlalchemy import select, and_
from sqlalchemy.ext.asyncio import AsyncSession

from src.database import get_db
from src.models import clinics, leads
from src.channels.adapter import parse_twilio_payload
from src.channels.twilio import validate_twilio_signature
from src.agent.engine import run_agent
from src.approval.slack import send_draft_for_approval, send_escalation_alert

router = APIRouter()


async def _find_or_create_lead(
    clinic_id: uuid.UUID, phone_number: str, db: AsyncSession
) -> uuid.UUID:
    result = await db.execute(
        select(leads.c.id).where(
            and_(leads.c.clinic_id == clinic_id, leads.c.phone_number == phone_number)
        )
    )
    row = result.scalar_one_or_none()
    if row:
        return row

    lead_id = uuid.uuid4()
    await db.execute(
        leads.insert().values(
            id=lead_id,
            clinic_id=clinic_id,
            phone_number=phone_number,
            created_at=datetime.now(timezone.utc),
        )
    )
    await db.commit()
    return lead_id


async def _process_message(
    lead_id: uuid.UUID,
    message_body: str,
    clinic: dict,
    phone_number: str,
    db: AsyncSession,
) -> None:
    """Run the agent loop and route the response to Slack for approval."""
    agent_response = await run_agent(lead_id, message_body, db)

    if agent_response.should_escalate:
        await send_escalation_alert(
            clinic=clinic,
            phone_number=phone_number,
            agent_text=agent_response.text,
            lead_id=lead_id,
        )
    else:
        await send_draft_for_approval(
            clinic=clinic,
            phone_number=phone_number,
            patient_message=message_body,
            agent_draft=agent_response.text,
            lead_id=lead_id,
        )


@router.post("/webhook/twilio")
async def twilio_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    x_twilio_signature: str = Header(default=""),
):
    form = await request.form()
    form_dict = dict(form)

    # Validate Twilio signature (skip in dev if header missing)
    if x_twilio_signature:
        url = str(request.url)
        if not validate_twilio_signature(url, form_dict, x_twilio_signature):
            return Response(status_code=403, content="Invalid signature")

    msg = parse_twilio_payload(form_dict)

    # Look up clinic by Twilio number
    result = await db.execute(
        select(clinics).where(clinics.c.twilio_number == msg.clinic_twilio_number)
    )
    clinic_row = result.mappings().one_or_none()
    if not clinic_row:
        return Response(status_code=404, content="Clinic not found")

    clinic = dict(clinic_row)
    lead_id = await _find_or_create_lead(clinic["id"], msg.phone_number, db)

    # Process in background so we return 200 within Twilio's 15s limit
    background_tasks.add_task(_process_message, lead_id, msg.body, clinic, msg.phone_number, db)

    # Return empty TwiML
    return Response(
        content='<?xml version="1.0" encoding="UTF-8"?><Response></Response>',
        media_type="application/xml",
    )
