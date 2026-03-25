"""POST /webhook/slack — Slack interactive message callbacks."""

import hashlib
import hmac
import json
import time
import uuid

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import get_settings
from src.database import get_db
from src.models import conversations
from src.channels.twilio import send_whatsapp_message
from src.approval.slack import update_slack_message, open_edit_modal

router = APIRouter()


def _verify_slack_signature(body: bytes, timestamp: str, signature: str) -> bool:
    if abs(time.time() - int(timestamp)) > 60 * 5:
        return False
    base = f"v0:{timestamp}:{body.decode('utf-8')}"
    computed = "v0=" + hmac.new(
        get_settings().slack_signing_secret.encode(), base.encode(), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(computed, signature)


@router.post("/webhook/slack")
async def slack_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    body = await request.body()
    timestamp = request.headers.get("X-Slack-Request-Timestamp", "0")
    signature = request.headers.get("X-Slack-Signature", "")

    if signature and not _verify_slack_signature(body, timestamp, signature):
        return Response(status_code=403, content="Invalid signature")

    form = await request.form()
    payload = json.loads(form.get("payload", "{}"))

    payload_type = payload.get("type")

    if payload_type == "block_actions":
        await _handle_block_action(payload, db)
    elif payload_type == "view_submission":
        await _handle_view_submission(payload, db)

    return Response(status_code=200)


async def _handle_block_action(payload: dict, db: AsyncSession) -> None:
    action = payload["actions"][0]
    action_id = action["action_id"]
    value = json.loads(action.get("value", "{}"))
    response_url = payload.get("response_url", "")

    if action_id == "approve_draft":
        lead_id = uuid.UUID(value["lead_id"])
        draft = value["draft"]
        phone = value["phone_number"]
        twilio_number = value["clinic_twilio_number"]

        # Update conversation approval status
        await db.execute(
            update(conversations)
            .where(conversations.c.lead_id == lead_id)
            .where(conversations.c.role == "assistant")
            .where(conversations.c.approval_status == "pending")
            .values(approval_status="approved", approved_content=draft)
        )
        await db.commit()

        # Send to patient
        await send_whatsapp_message(to=phone, body=draft, from_number=twilio_number)

        # Update Slack message
        user = payload.get("user", {}).get("name", "someone")
        await update_slack_message(response_url, f"✅ Approved and sent by {user}")

    elif action_id == "edit_draft":
        trigger_id = payload.get("trigger_id", "")
        await open_edit_modal(
            trigger_id=trigger_id,
            draft_text=value.get("draft", ""),
            callback_value=json.dumps(value),
        )

    elif action_id == "reject_draft":
        lead_id = uuid.UUID(value["lead_id"])
        await db.execute(
            update(conversations)
            .where(conversations.c.lead_id == lead_id)
            .where(conversations.c.role == "assistant")
            .where(conversations.c.approval_status == "pending")
            .values(approval_status="rejected")
        )
        await db.commit()

        user = payload.get("user", {}).get("name", "someone")
        await update_slack_message(response_url, f"❌ Rejected by {user}. Handle manually.")


async def _handle_view_submission(payload: dict, db: AsyncSession) -> None:
    """Handle the edit modal submission."""
    metadata = json.loads(payload["view"].get("private_metadata", "{}"))
    values = payload["view"]["state"]["values"]
    edited_text = values["edited_text_block"]["edited_text"]["value"]

    lead_id = uuid.UUID(metadata["lead_id"])
    phone = metadata["phone_number"]
    twilio_number = metadata["clinic_twilio_number"]

    # Update DB
    await db.execute(
        update(conversations)
        .where(conversations.c.lead_id == lead_id)
        .where(conversations.c.role == "assistant")
        .where(conversations.c.approval_status == "pending")
        .values(approval_status="edited", approved_content=edited_text)
    )
    await db.commit()

    # Send edited version
    await send_whatsapp_message(to=phone, body=edited_text, from_number=twilio_number)
