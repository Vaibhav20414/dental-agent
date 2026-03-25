"""Conversation state tracking and transition validation."""

VALID_STATES = {
    "GREETING",
    "NEED_ID",
    "IMPLANT_EDUCATE",
    "INSURANCE_CHECK",
    "SUGGEST_APPOINTMENT",
    "CONFIRM_BOOKING",
    "ESCALATE",
    "GENERIC_QUALIFY",
    "CONVERSATION_COMPLETE",
}

# Maps each state to the set of states it can transition to.
VALID_TRANSITIONS = {
    "GREETING": {"NEED_ID"},
    "NEED_ID": {"IMPLANT_EDUCATE", "SUGGEST_APPOINTMENT", "GENERIC_QUALIFY", "ESCALATE"},
    "IMPLANT_EDUCATE": {"INSURANCE_CHECK", "SUGGEST_APPOINTMENT", "ESCALATE"},
    "INSURANCE_CHECK": {"SUGGEST_APPOINTMENT", "ESCALATE"},
    "SUGGEST_APPOINTMENT": {"CONFIRM_BOOKING", "ESCALATE"},
    "CONFIRM_BOOKING": {"CONVERSATION_COMPLETE"},
    "GENERIC_QUALIFY": {"SUGGEST_APPOINTMENT", "CONFIRM_BOOKING", "ESCALATE"},
    "ESCALATE": set(),
    "CONVERSATION_COMPLETE": set(),
}


def is_valid_transition(current: str, next_state: str) -> bool:
    if current not in VALID_TRANSITIONS:
        return False
    return next_state in VALID_TRANSITIONS[current]


def infer_state_from_tool_call(tool_name: str, current_state: str) -> str | None:
    """Infer the new conversation state based on which tool the agent called."""
    mapping = {
        "score_lead": None,  # scoring doesn't change state
        "suggest_appointment": "SUGGEST_APPOINTMENT",
        "confirm_appointment": "CONFIRM_BOOKING",
        "escalate": "ESCALATE",
    }
    new_state = mapping.get(tool_name)
    if new_state and new_state != current_state:
        return new_state
    return None
