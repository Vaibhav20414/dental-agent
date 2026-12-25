"""A draft that can't reach Slack must be held, never lost or sent unapproved."""

import uuid
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from src.agent.engine import AgentResponse
from src.approval import slack
from src.tasks import agent as task

CLINIC = {"slack_channel_id": "C1", "slack_webhook_url": "https://hooks.example", "twilio_number": "+910000000001"}


async def _post(clinic, status, **body):
    transport = httpx.MockTransport(lambda request: httpx.Response(status, **body))
    client = httpx.AsyncClient(transport=transport)
    with patch.object(slack.httpx, "AsyncClient", return_value=client), patch.object(
        slack, "get_settings", return_value=MagicMock(slack_bot_token="x")
    ):
        await slack._post_to_slack(clinic, [], "text")


@pytest.mark.asyncio
async def test_slack_api_error_in_200_response_raises():
    with pytest.raises(slack.SlackDeliveryError, match="invalid_auth"):
        await _post(CLINIC, 200, json={"ok": False, "error": "invalid_auth"})


@pytest.mark.asyncio
async def test_slack_webhook_http_error_raises():
    with pytest.raises(slack.SlackDeliveryError):
        await _post({**CLINIC, "slack_channel_id": None}, 404, text="no_service")


@pytest.mark.asyncio
async def test_slack_success_does_not_raise():
    await _post(CLINIC, 200, json={"ok": True})
    await _post({**CLINIC, "slack_channel_id": None}, 200, text="ok")


async def _process(slack_fn, slack_error, escalate=False):
    """Run the task for a first-turn reply (needs approval) and return (whatsapp, hold) mocks."""
    db = AsyncMock()

    @asynccontextmanager
    async def session():
        yield db

    reply = AgentResponse(text="Hello", lead_id=uuid.uuid4(), should_escalate=escalate)
    with patch.multiple(
        task,
        get_session=session,
        get_job=AsyncMock(return_value={"status": "pending"}),
        mark_running=AsyncMock(),
        mark_completed=AsyncMock(),
        mark_failed=AsyncMock(),
        _load_clinic=AsyncMock(return_value=CLINIC),
        run_agent=AsyncMock(return_value=reply),
        send_whatsapp_message=AsyncMock(return_value="SM1"),
        _hold_latest_reply=AsyncMock(),
        **{slack_fn: AsyncMock(side_effect=slack_error)},
    ):
        await task._async_process(uuid.uuid4(), reply.lead_id, "hi", "+910000000000", 0)
        return task.send_whatsapp_message, task._hold_latest_reply


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [slack.SlackDeliveryError("invalid_auth"), httpx.ConnectError("down")])
async def test_failed_draft_is_held_not_sent(error):
    whatsapp, hold = await _process("send_draft_for_approval", error)
    whatsapp.assert_not_called()
    hold.assert_awaited_once()


@pytest.mark.asyncio
async def test_delivered_draft_is_not_held():
    whatsapp, hold = await _process("send_draft_for_approval", None)
    whatsapp.assert_not_called()
    hold.assert_not_called()


@pytest.mark.asyncio
async def test_failed_escalation_alert_is_held():
    whatsapp, hold = await _process("send_escalation_alert", httpx.ConnectError("down"), escalate=True)
    whatsapp.assert_not_called()
    hold.assert_awaited_once()
