"""Test agent loop with mocked Anthropic API."""

import json
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.agent.engine import run_agent, AgentResponse


def _make_lead_row(clinic_id, state="GREETING"):
    return {
        "id": uuid.uuid4(),
        "clinic_id": clinic_id,
        "phone_number": "+919876543210",
        "name": None,
        "procedure_interest": None,
        "has_insurance": None,
        "urgency": None,
        "funnel_stage": "inquiry",
        "estimated_value_inr": 0,
        "conversation_state": state,
        "source_channel": "whatsapp",
    }


def _make_clinic_row():
    return {
        "id": uuid.uuid4(),
        "name": "SmileCraft Dental",
        "agent_name": "Priya",
        "doctor_name": "Dr. Mehta",
        "doctor_implant_count": "500+",
        "address": "123, 4th Cross, Koramangala, Bengaluru 560034",
        "implant_starting_price": "₹35,000",
        "implant_brand": "Nobel Biocare",
        "clinic_hours": "Mon–Sat, 9 AM – 7 PM",
        "emergency_number": "+919800000000",
        "twilio_number": "+911234567890",
        "slack_webhook_url": "https://hooks.slack.com/test",
        "slack_channel_id": "C123",
        "available_slots": {},
    }


def _mock_text_response(text: str):
    """Create a mock Anthropic response with a text block and end_turn stop."""
    block = MagicMock()
    block.type = "text"
    block.text = text
    response = MagicMock()
    response.content = [block]
    response.stop_reason = "end_turn"
    return response


def _mock_tool_response(tool_name: str, tool_input: dict, tool_id: str = "toolu_123"):
    """Create a mock Anthropic response with a tool_use block."""
    block = MagicMock()
    block.type = "tool_use"
    block.id = tool_id
    block.name = tool_name
    block.input = tool_input
    response = MagicMock()
    response.content = [block]
    response.stop_reason = "tool_use"
    return response


def _mock_settings():
    s = MagicMock()
    s.anthropic_api_key = "test-key"
    return s


class TestAgentLoop:
    @pytest.mark.asyncio
    @patch("src.agent.engine.get_settings", side_effect=lambda: _mock_settings())
    @patch("src.agent.engine.anthropic.AsyncAnthropic")
    async def test_simple_text_response(self, mock_anthropic_cls, _mock_get_settings):
        """Agent returns text without tool calls."""
        clinic = _make_clinic_row()
        lead = _make_lead_row(clinic["id"])
        lead_id = lead["id"]

        # Mock DB
        db = AsyncMock()

        # Lead query
        lead_result = MagicMock()
        lead_result.mappings.return_value.one.return_value = lead

        # Clinic query
        clinic_result = MagicMock()
        clinic_result.mappings.return_value.one.return_value = clinic

        # History query (empty)
        history_result = MagicMock()
        history_result.mappings.return_value.all.return_value = []

        db.execute = AsyncMock(side_effect=[lead_result, clinic_result, history_result, None, None, None, None, None, None])
        db.commit = AsyncMock()

        # Mock Anthropic
        mock_client = AsyncMock()
        mock_client.messages.create = AsyncMock(
            return_value=_mock_text_response("Hi! Thanks for reaching out. Have you visited us before?")
        )
        mock_anthropic_cls.return_value = mock_client

        response = await run_agent(lead_id, "Hi, I want to know about implants", db)

        assert isinstance(response, AgentResponse)
        assert "visited" in response.text.lower() or "reaching out" in response.text.lower()
        assert response.should_escalate is False

    @pytest.mark.asyncio
    @patch("src.agent.engine.get_settings", side_effect=lambda: _mock_settings())
    @patch("src.agent.engine.anthropic.AsyncAnthropic")
    @patch("src.agent.tools.execute_tool")
    async def test_escalation_flag(self, mock_execute, mock_anthropic_cls, _mock_get_settings):
        """Agent sets should_escalate when escalate tool is called."""
        clinic = _make_clinic_row()
        lead = _make_lead_row(clinic["id"], state="IMPLANT_EDUCATE")
        lead_id = lead["id"]

        db = AsyncMock()

        lead_result = MagicMock()
        lead_result.mappings.return_value.one.return_value = lead
        clinic_result = MagicMock()
        clinic_result.mappings.return_value.one.return_value = clinic
        history_result = MagicMock()
        history_result.mappings.return_value.all.return_value = []

        db.execute = AsyncMock(side_effect=[lead_result, clinic_result, history_result] + [None] * 10)
        db.commit = AsyncMock()

        # First call returns escalate tool, second call returns text
        tool_response = _mock_tool_response("escalate", {
            "reason": "patient_frustrated",
            "context_summary": "Patient is very upset."
        })
        text_response = _mock_text_response("Let me connect you with Dr. Mehta's team directly.")

        mock_client = AsyncMock()
        mock_client.messages.create = AsyncMock(side_effect=[tool_response, text_response])
        mock_anthropic_cls.return_value = mock_client

        mock_execute.return_value = {"status": "escalated", "reason": "patient_frustrated"}

        response = await run_agent(lead_id, "I am very unhappy with this!", db)

        assert response.should_escalate is True
        assert "escalate" in response.tool_calls_made

    @pytest.mark.asyncio
    @patch("src.agent.engine.get_settings", side_effect=lambda: _mock_settings())
    @patch("src.agent.engine.anthropic.AsyncAnthropic")
    async def test_refusal_escalates_with_handoff_text(self, mock_anthropic_cls, _mock_get_settings):
        """A model refusal has no usable text, so hand off to a human."""
        clinic = _make_clinic_row()
        lead = _make_lead_row(clinic["id"])
        lead_result, clinic_result, history_result = MagicMock(), MagicMock(), MagicMock()
        lead_result.mappings.return_value.one.return_value = lead
        clinic_result.mappings.return_value.one.return_value = clinic
        history_result.mappings.return_value.all.return_value = []
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[lead_result, clinic_result, history_result] + [None] * 10)

        refusal = MagicMock(content=[], stop_reason="refusal")
        mock_anthropic_cls.return_value.messages.create = AsyncMock(return_value=refusal)

        response = await run_agent(lead["id"], "hello", db)

        assert response.should_escalate is True
        assert "Dr. Mehta" in response.text

    @pytest.mark.asyncio
    @patch("src.agent.engine.get_settings", side_effect=lambda: _mock_settings())
    @patch("src.agent.engine.anthropic.AsyncAnthropic")
    @patch("src.agent.engine.execute_tool", new_callable=AsyncMock)
    async def test_thinking_blocks_replayed_in_tool_loop(self, mock_execute, mock_anthropic_cls, _mock_get_settings):
        """Thinking blocks must go back to the API unchanged alongside tool_use."""
        clinic = _make_clinic_row()
        lead = _make_lead_row(clinic["id"], state="NEED_ID")
        lead_result, clinic_result, history_result = MagicMock(), MagicMock(), MagicMock()
        lead_result.mappings.return_value.one.return_value = lead
        clinic_result.mappings.return_value.one.return_value = clinic
        history_result.mappings.return_value.all.return_value = []
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[lead_result, clinic_result, history_result] + [None] * 10)
        mock_execute.return_value = {"status": "ok"}

        thinking = MagicMock(type="thinking", thinking="", signature="sig")
        tool_response = _mock_tool_response("score_lead", {})
        tool_response.content.insert(0, thinking)
        create = AsyncMock(side_effect=[tool_response, _mock_text_response("Done")])
        mock_anthropic_cls.return_value.messages.create = create

        await run_agent(lead["id"], "I need an implant", db)

        sent = create.call_args_list[1].kwargs["messages"]
        assistant = next(m for m in sent if m["role"] == "assistant")
        assert assistant["content"][0] is thinking
