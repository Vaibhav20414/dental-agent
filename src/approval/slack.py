"""Slack draft/approve/reject interactive messages for the approval flow."""

import json
import uuid

import httpx

from src.config import get_settings


class SlackDeliveryError(Exception):
    """Slack did not accept a message."""


async def send_draft_for_approval(
    clinic: dict,
    phone_number: str,
    patient_message: str,
    agent_draft: str,
    lead_id: uuid.UUID,
    trace_id: str | None = None,
) -> None:
    """Send an agent-drafted response to Slack for human approval."""
    blocks = [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"*Patient:* `{phone_number}`\n*Patient said:* {patient_message}",
            },
        },
        {"type": "divider"},
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"*AI drafted:*\n{agent_draft}",
            },
        },
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"trace_id: `{trace_id}`" if trace_id else f"lead_id: `{lead_id}`",
                }
            ],
        },
        {
            "type": "actions",
            "block_id": f"approval_{lead_id}",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Approve ✅"},
                    "style": "primary",
                    "action_id": "approve_draft",
                    "value": json.dumps({
                        "lead_id": str(lead_id),
                        "phone_number": phone_number,
                        "draft": agent_draft,
                        "clinic_twilio_number": clinic["twilio_number"],
                    }),
                },
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Edit ✏️"},
                    "action_id": "edit_draft",
                    "value": json.dumps({
                        "lead_id": str(lead_id),
                        "phone_number": phone_number,
                        "draft": agent_draft,
                        "clinic_twilio_number": clinic["twilio_number"],
                    }),
                },
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Reject ❌"},
                    "style": "danger",
                    "action_id": "reject_draft",
                    "value": json.dumps({
                        "lead_id": str(lead_id),
                        "phone_number": phone_number,
                    }),
                },
            ],
        },
    ]

    await _post_to_slack(clinic, blocks, f"Draft for {phone_number}")


async def send_escalation_alert(
    clinic: dict,
    phone_number: str,
    agent_text: str,
    lead_id: uuid.UUID,
    trace_id: str | None = None,
) -> None:
    """Send an escalation notification to Slack (no approval buttons)."""
    blocks = [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"🚨 *Escalation — Patient `{phone_number}`*\n"
                    f"The AI agent has escalated this conversation. Please take over.\n\n"
                    f"*Last AI message:*\n{agent_text}"
                ),
            },
        },
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"trace_id: `{trace_id}`" if trace_id else f"lead_id: `{lead_id}`",
                }
            ],
        },
    ]
    await _post_to_slack(clinic, blocks, f"Escalation for {phone_number}")


async def send_booking_notification(
    clinic: dict,
    phone_number: str,
    date_str: str,
    time_str: str,
) -> None:
    """Send an FYI booking alert to Slack."""
    blocks = [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"📅 *New booking!*\n"
                    f"Patient `{phone_number}` booked a consultation on *{date_str}* at *{time_str}*."
                ),
            },
        },
    ]
    await _post_to_slack(clinic, blocks, f"Booking for {phone_number}")


async def update_slack_message(
    response_url: str,
    replacement_text: str,
) -> None:
    """Replace Slack interactive message with a status update."""
    async with httpx.AsyncClient() as client:
        await client.post(
            response_url,
            json={
                "replace_original": True,
                "text": replacement_text,
            },
        )


async def open_edit_modal(
    trigger_id: str,
    draft_text: str,
    callback_value: str,
) -> None:
    """Open a Slack modal pre-filled with the draft for editing."""
    view = {
        "type": "modal",
        "callback_id": "edit_draft_modal",
        "private_metadata": callback_value,
        "title": {"type": "plain_text", "text": "Edit message"},
        "submit": {"type": "plain_text", "text": "Send edited"},
        "blocks": [
            {
                "type": "input",
                "block_id": "edited_text_block",
                "element": {
                    "type": "plain_text_input",
                    "action_id": "edited_text",
                    "multiline": True,
                    "initial_value": draft_text,
                },
                "label": {"type": "plain_text", "text": "Message to patient"},
            }
        ],
    }
    async with httpx.AsyncClient() as client:
        await client.post(
            "https://slack.com/api/views.open",
            headers={"Authorization": f"Bearer {get_settings().slack_bot_token}"},
            json={"trigger_id": trigger_id, "view": view},
        )


# ---------------------------------------------------------------------------
# Internal
# ---------------------------------------------------------------------------

async def _post_to_slack(clinic: dict, blocks: list, fallback_text: str) -> None:
    """Post a Block Kit message to the clinic's Slack channel.

    Raises SlackDeliveryError if Slack rejects it, httpx.HTTPError if unreachable.
    """
    # Prefer Slack API with channel_id if available, else use webhook URL
    if clinic.get("slack_channel_id"):
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                "https://slack.com/api/chat.postMessage",
                headers={"Authorization": f"Bearer {get_settings().slack_bot_token}"},
                json={
                    "channel": clinic["slack_channel_id"],
                    "blocks": blocks,
                    "text": fallback_text,
                },
            )
        if resp.status_code != 200:
            raise SlackDeliveryError(f"HTTP {resp.status_code}")
        # The Slack API reports errors such as a bad token as HTTP 200 with ok=false
        data = resp.json()
        if not data.get("ok"):
            raise SlackDeliveryError(data.get("error", "unknown_error"))
    else:
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                clinic["slack_webhook_url"],
                json={"blocks": blocks, "text": fallback_text},
            )
        if resp.status_code != 200:
            raise SlackDeliveryError(f"HTTP {resp.status_code}")
