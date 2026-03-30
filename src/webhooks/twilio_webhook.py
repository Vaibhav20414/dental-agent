"""POST /webhook/twilio — inbound WhatsApp messages."""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, Request, Response
from sqlalchemy import select, and_
from sqlalchemy.ext.asyncio import AsyncSession

from src.database import get_db
from src.models import clinics, leads, conversations, processed_message_ids
from src.channels.adapter import parse_twilio_payload
from src.channels.twilio import validate_twilio_signature
from src.rate_limit import check_rate_limit
from src.tasks.agent import TASK_NAME, process_inbound_message
from src.tasks.job_store import create_job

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


async def _get_conversation_turn_count(lead_id: uuid.UUID, db: AsyncSession) -> int:
    """Count the number of assistant messages for this lead (proxy for turn count)."""
    result = await db.execute(
        select(conversations.c.id).where(
            and_(
                conversations.c.lead_id == lead_id,
                conversations.c.role == "assistant",
            )
        )
    )
    rows = result.all()
    return len(rows)



@router.post("/webhook/twilio")
async def twilio_webhook(
    request: Request,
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
    message_sid = form_dict.get("MessageSid", "")

    # Rate limiting — check before any DB work
    allowed, limit_reason = await check_rate_limit(msg.phone_number)
    if not allowed:
        return Response(
            content='<?xml version="1.0" encoding="UTF-8"?><Response></Response>',
            media_type="application/xml",
            status_code=429,
        )

    # Idempotency check — deduplicate Twilio retries
    if message_sid:
        existing = await db.execute(
            select(processed_message_ids.c.id).where(
                processed_message_ids.c.message_sid == message_sid
            )
        )
        if existing.scalar_one_or_none() is not None:
            return Response(
                content='<?xml version="1.0" encoding="UTF-8"?><Response></Response>',
                media_type="application/xml",
            )

        # Insert MessageSid to claim this message
        await db.execute(
            processed_message_ids.insert().values(
                message_sid=message_sid,
                created_at=datetime.now(timezone.utc),
            )
        )
        await db.commit()

    # Look up clinic by Twilio number
    result = await db.execute(
        select(clinics).where(clinics.c.twilio_number == msg.clinic_twilio_number)
    )
    clinic_row = result.mappings().one_or_none()
    if not clinic_row:
        return Response(status_code=404, content="Clinic not found")

    clinic = dict(clinic_row)
    lead_id = await _find_or_create_lead(clinic["id"], msg.phone_number, db)
    turn_count = await _get_conversation_turn_count(lead_id, db)

    # Create job record BEFORE enqueuing — ensures it's visible even if worker picks
    # it up instantly, and provides the idempotency key for the task.
    job_id = uuid.uuid4()
    await create_job(
        job_id=job_id,
        task_name=TASK_NAME,
        lead_id=lead_id,
        message_sid=message_sid,
        payload={
            "lead_id": str(lead_id),
            "message_body": msg.body,
            "phone_number": msg.phone_number,
            "turn_count": turn_count,
        },
        db=db,
    )
    await db.commit()

    # Dispatch to Celery: durable queue, auto-retry, survives server crashes
    process_inbound_message.delay(str(job_id), str(lead_id), msg.body, msg.phone_number, turn_count)

    # Return empty TwiML
    return Response(
        content='<?xml version="1.0" encoding="UTF-8"?><Response></Response>',
        media_type="application/xml",
    )
