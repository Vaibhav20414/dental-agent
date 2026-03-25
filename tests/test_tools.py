"""Test tool execution handlers with mocked database."""

import uuid
from datetime import date, time, datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio

from src.agent.tools import (
    execute_tool,
    SCORE_LEAD_TOOL,
    SUGGEST_APPOINTMENT_TOOL,
    CONFIRM_APPOINTMENT_TOOL,
    ESCALATE_TOOL,
    ALL_TOOLS,
)


class TestToolDefinitions:
    def test_all_tools_have_required_fields(self):
        for tool in ALL_TOOLS:
            assert "name" in tool
            assert "description" in tool
            assert "input_schema" in tool
            assert tool["input_schema"]["type"] == "object"

    def test_score_lead_required_params(self):
        required = SCORE_LEAD_TOOL["input_schema"]["required"]
        assert "procedure_interest" in required
        assert "urgency" in required
        assert "estimated_value_inr" in required

    def test_confirm_appointment_required_params(self):
        required = CONFIRM_APPOINTMENT_TOOL["input_schema"]["required"]
        assert "slot_id" in required

    def test_escalate_required_params(self):
        required = ESCALATE_TOOL["input_schema"]["required"]
        assert "reason" in required
        assert "context_summary" in required


class TestExecuteToolRouting:
    @pytest.mark.asyncio
    async def test_unknown_tool_returns_error(self):
        db = AsyncMock()
        result = await execute_tool(
            "nonexistent_tool", {}, uuid.uuid4(), uuid.uuid4(), {}, db
        )
        assert "error" in result
        assert "Unknown tool" in result["error"]


class TestScoreLeadLogic:
    @pytest.mark.asyncio
    async def test_score_lead_updates_lead(self):
        db = AsyncMock()
        db.execute = AsyncMock()
        db.commit = AsyncMock()

        lead_id = uuid.uuid4()
        clinic_id = uuid.uuid4()

        result = await execute_tool(
            "score_lead",
            {
                "procedure_interest": "implant",
                "urgency": "high",
                "estimated_value_inr": 50000,
                "has_insurance": True,
            },
            lead_id,
            clinic_id,
            {},
            db,
        )

        assert result["status"] == "scored"
        assert result["lead_id"] == str(lead_id)
        # Verify DB was called (update + event insert + commit)
        assert db.execute.call_count >= 2
        assert db.commit.called


class TestEscalateLogic:
    @pytest.mark.asyncio
    async def test_escalate_returns_reason(self):
        db = AsyncMock()
        db.execute = AsyncMock()
        db.commit = AsyncMock()

        result = await execute_tool(
            "escalate",
            {
                "reason": "patient_frustrated",
                "context_summary": "Patient is upset about wait times.",
            },
            uuid.uuid4(),
            uuid.uuid4(),
            {},
            db,
        )

        assert result["status"] == "escalated"
        assert result["reason"] == "patient_frustrated"
