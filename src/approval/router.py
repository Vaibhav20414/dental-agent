"""Confidence-based auto-routing for agent responses."""

import re


def should_auto_send(
    response_text: str,
    tool_calls_made: list,
    conversation_turn: int,
) -> tuple[bool, float]:
    """
    Determine whether a response should be auto-sent or routed to Slack approval.

    Returns (auto_send, confidence_score).
    """
    # Escalation always requires human review
    if "escalate" in tool_calls_made:
        return False, 0.0

    # Price figures present — needs review
    if re.search(r"₹\s*\d", response_text):
        return False, 0.3

    # First turn — needs review
    if conversation_turn == 1:
        return False, 0.7

    # Long response — needs review
    if len(response_text) > 300:
        return False, 0.6

    # Booking confirmed — high confidence
    if "confirm_appointment" in tool_calls_made:
        return True, 0.95

    # Appointment suggested — high confidence
    if "suggest_appointment" in tool_calls_made:
        return True, 0.90

    # Default — auto send
    return True, 0.85
