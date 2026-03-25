"""POST /webhook/twilio — inbound WhatsApp messages."""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Request, Response
from sqlalchemy import select, and_, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.database import get_db
from src.models import clinics, leads, conversations, processed_message_ids
from src.channels.adapter import parse_twilio_payload
from src.channels.twilio import validate_twilio_signature, send_whatsapp_message
from src.agent.engine import run_agent
from src.approval.slack import send_draft_for_approval, send_escalation_alert
from src.approval.router import should_auto_send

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


async def _process_message(
    lead_id: uuid.UUID,
    message_body: str,
    clinic: dict,
    phone_number: str,
    turn_count: int,
    db: AsyncSession,
) -> None:
    """Run the agent loop and route the response based on confidence score."""
    agent_response = await run_agent(lead_id, message_body, db)

    if agent_response.should_escalate:
        await send_escalation_alert(
            clinic=clinic,
            phone_number=phone_number,
            agent_text=agent_response.text,
            lead_id=lead_id,
        )
        return

    auto_send, confidence = should_auto_send(
        response_text=agent_response.text,
        tool_calls_made=agent_response.tool_calls_made or [],
        conversation_turn=turn_count + 1,
    )

    if auto_send:
        # Send directly via Twilio
        await send_whatsapp_message(
            to=phone_number,
            body=agent_response.text,
            from_number=clinic["twilio_number"],
        )
        # Mark the latest assistant conversation row as auto_sent
        await db.execute(
            update(conversations)
            .where(conversations.c.lead_id == lead_id)
            .where(conversations.c.role == "assistant")
            .where(conversations.c.approval_status == "pending")
            .values(approval_status="auto_sent")
        )
        await db.commit()
    else:
        # Send to Slack for human approval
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
    message_sid = form_dict.get("MessageSid", "")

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

    # Process in background so we return 200 within Twilio's 15s limit
    background_tasks.add_task(
        _process_message, lead_id, msg.body, clinic, msg.phone_number, turn_count, db
    )

    # Return empty TwiML
    return Response(
        content='<?xml version="1.0" encoding="UTF-8"?><Response></Response>',
        media_type="application/xml",
    )
