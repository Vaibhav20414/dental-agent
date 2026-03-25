"""Test state machine transitions."""

import pytest
from src.agent.state import is_valid_transition, infer_state_from_tool_call, VALID_STATES


class TestValidTransitions:
    def test_greeting_to_need_id(self):
        assert is_valid_transition("GREETING", "NEED_ID") is True

    def test_greeting_to_confirm_booking_invalid(self):
        assert is_valid_transition("GREETING", "CONFIRM_BOOKING") is False

    def test_need_id_to_implant_educate(self):
        assert is_valid_transition("NEED_ID", "IMPLANT_EDUCATE") is True

    def test_need_id_to_suggest_appointment(self):
        """Fast-booking users skip educate and insurance."""
        assert is_valid_transition("NEED_ID", "SUGGEST_APPOINTMENT") is True

    def test_need_id_to_generic_qualify(self):
        assert is_valid_transition("NEED_ID", "GENERIC_QUALIFY") is True

    def test_implant_educate_to_insurance_check(self):
        assert is_valid_transition("IMPLANT_EDUCATE", "INSURANCE_CHECK") is True

    def test_implant_educate_skip_to_suggest(self):
        """When no cost concern, skip insurance."""
        assert is_valid_transition("IMPLANT_EDUCATE", "SUGGEST_APPOINTMENT") is True

    def test_suggest_to_confirm(self):
        assert is_valid_transition("SUGGEST_APPOINTMENT", "CONFIRM_BOOKING") is True

    def test_suggest_to_escalate(self):
        assert is_valid_transition("SUGGEST_APPOINTMENT", "ESCALATE") is True

    def test_confirm_to_complete(self):
        assert is_valid_transition("CONFIRM_BOOKING", "CONVERSATION_COMPLETE") is True

    def test_escalate_is_terminal(self):
        for state in VALID_STATES:
            assert is_valid_transition("ESCALATE", state) is False

    def test_complete_is_terminal(self):
        for state in VALID_STATES:
            assert is_valid_transition("CONVERSATION_COMPLETE", state) is False

    def test_invalid_source_state(self):
        assert is_valid_transition("NONEXISTENT", "GREETING") is False


class TestInferStateFromTool:
    def test_score_lead_no_change(self):
        assert infer_state_from_tool_call("score_lead", "NEED_ID") is None

    def test_suggest_appointment(self):
        assert infer_state_from_tool_call("suggest_appointment", "INSURANCE_CHECK") == "SUGGEST_APPOINTMENT"

    def test_confirm_appointment(self):
        assert infer_state_from_tool_call("confirm_appointment", "SUGGEST_APPOINTMENT") == "CONFIRM_BOOKING"

    def test_escalate(self):
        assert infer_state_from_tool_call("escalate", "NEED_ID") == "ESCALATE"

    def test_same_state_no_change(self):
        assert infer_state_from_tool_call("suggest_appointment", "SUGGEST_APPOINTMENT") is None

    def test_unknown_tool(self):
        assert infer_state_from_tool_call("unknown_tool", "GREETING") is None
