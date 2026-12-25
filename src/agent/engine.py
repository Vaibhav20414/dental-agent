"""Core agent loop — takes an incoming message, runs it through Claude, returns response."""

import json
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

import anthropic
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import get_settings
from src.models import leads, conversations, clinics, conversation_events
from src.agent.prompts import load_system_prompt
from src.agent.tools import ALL_TOOLS, execute_tool
from src.agent.state import infer_state_from_tool_call

MAX_HISTORY = 20
MAX_TOOL_ROUNDS = 5
MODEL = "claude-sonnet-5-6"
# Thinking is always on for this model and counts toward max_tokens, so leave headroom.
# Reply length is controlled by the system prompt, not by this limit.
MAX_TOKENS = 8000
EFFORT = "low"


@dataclass
class AgentResponse:
    text: str
    lead_id: uuid.UUID
    should_escalate: bool = False
    tool_calls_made: list | None = None
    confidence_score: float = 0.0


async def run_agent(lead_id: uuid.UUID, incoming_message: str, db: AsyncSession) -> AgentResponse:
    """
    Core agent loop. Takes an incoming message, runs it through Claude,
    handles tool calls, and returns the agent's response.

    This function does NOT send the response to the patient.
    It returns the response for the approval layer to handle.
    """
    start_ms = time.time()

    # 1. Load lead
    result = await db.execute(select(leads).where(leads.c.id == lead_id))
    lead = result.mappings().one()

    # 2. Load clinic
    result = await db.execute(select(clinics).where(clinics.c.id == lead["clinic_id"]))
    clinic = dict(result.mappings().one())

    # 3. Load conversation history (last N messages)
    result = await db.execute(
        select(conversations.c.role, conversations.c.content, conversations.c.tool_calls, conversations.c.tool_results)
        .where(conversations.c.lead_id == lead_id)
        .order_by(conversations.c.created_at.desc())
        .limit(MAX_HISTORY)
    )
    history_rows = list(result.mappings().all())
    history_rows.reverse()  # chronological order

    # 4. Build system prompt
    system_prompt = load_system_prompt(clinic)

    # 5. Build messages array
    messages = []
    for row in history_rows:
        if row["role"] == "assistant" and row["tool_calls"]:
            # Reconstruct assistant message with tool_use blocks
            content_blocks = []
            if row["content"]:
                content_blocks.append({"type": "text", "text": row["content"]})
            for tc in row["tool_calls"]:
                content_blocks.append({
                    "type": "tool_use",
                    "id": tc["id"],
                    "name": tc["name"],
                    "input": tc["input"],
                })
            messages.append({"role": "assistant", "content": content_blocks})
            # Add tool results as a user message
            if row["tool_results"]:
                tool_result_blocks = []
                for tr in row["tool_results"]:
                    tool_result_blocks.append({
                        "type": "tool_result",
                        "tool_use_id": tr["tool_use_id"],
                        "content": json.dumps(tr["result"]),
                    })
                messages.append({"role": "user", "content": tool_result_blocks})
        else:
            messages.append({"role": row["role"], "content": row["content"]})

    # Add the new user message
    messages.append({"role": "user", "content": incoming_message})

    # 6. Save user message to DB
    now = datetime.now(timezone.utc)
    await db.execute(
        conversations.insert().values(
            id=uuid.uuid4(),
            lead_id=lead_id,
            role="user",
            content=incoming_message,
            approval_status="auto_sent",
            created_at=now,
        )
    )
    await db.execute(
        update(leads).where(leads.c.id == lead_id).values(last_message_at=now)
    )

    # Log receive event
    await db.execute(
        conversation_events.insert().values(
            id=uuid.uuid4(),
            clinic_id=lead["clinic_id"],
            lead_id=lead_id,
            event_type="message_received",
            message_content=incoming_message,
            channel="whatsapp",
            hour_of_day=now.hour,
            day_of_week=now.weekday(),
        )
    )
    await db.commit()

    # 7. Agent loop — call Claude, handle tool calls, repeat
    client = anthropic.AsyncAnthropic(api_key=get_settings().anthropic_api_key)
    all_tool_calls = []
    should_escalate = False

    for _ in range(MAX_TOOL_ROUNDS):
        response = await client.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            output_config={"effort": EFFORT},
            system=system_prompt,
            messages=messages,
            tools=ALL_TOOLS,
        )

        # Extract text blocks and tool_use blocks
        text_parts = []
        tool_uses = []
        if response.stop_reason == "refusal":
            # Any partial content is unusable — hand off to a human
            text_parts = [
                f"Let me connect you with {clinic['doctor_name']}'s team directly — "
                "they'll be able to help you with this right away."
            ]
            should_escalate = True
            break

        for block in response.content:
            if block.type == "text":
                text_parts.append(block.text)
            elif block.type == "tool_use":
                tool_uses.append(block)

        if not tool_uses:
            # No tool calls — we're done
            break

        # Echo the content back unchanged — thinking blocks must be preserved
        messages.append({"role": "assistant", "content": response.content})

        # Execute each tool and collect results
        tool_result_blocks = []
        for tu in tool_uses:
            result_data = await execute_tool(
                tool_name=tu.name,
                tool_input=tu.input,
                lead_id=lead_id,
                clinic_id=lead["clinic_id"],
                clinic=clinic,
                db=db,
            )
            tool_result_blocks.append({
                "type": "tool_result",
                "tool_use_id": tu.id,
                "content": json.dumps(result_data),
            })
            all_tool_calls.append({
                "id": tu.id,
                "name": tu.name,
                "input": tu.input,
                "result": result_data,
            })

            # Update state from tool
            new_state = infer_state_from_tool_call(tu.name, lead["conversation_state"])
            if new_state:
                await db.execute(
                    update(leads).where(leads.c.id == lead_id).values(conversation_state=new_state)
                )
                lead = dict(lead)
                lead["conversation_state"] = new_state

            if tu.name == "escalate":
                should_escalate = True

        messages.append({"role": "user", "content": tool_result_blocks})

    # 8. Final text
    final_text = "\n".join(text_parts) if text_parts else ""

    # 9. Calculate response time
    response_time_ms = int((time.time() - start_ms) * 1000)

    # 10. Save assistant message
    tool_calls_json = None
    tool_results_json = None
    if all_tool_calls:
        tool_calls_json = [{"id": tc["id"], "name": tc["name"], "input": tc["input"]} for tc in all_tool_calls]
        tool_results_json = [{"tool_use_id": tc["id"], "result": tc["result"]} for tc in all_tool_calls]

    await db.execute(
        conversations.insert().values(
            id=uuid.uuid4(),
            lead_id=lead_id,
            role="assistant",
            content=final_text,
            tool_calls=tool_calls_json,
            tool_results=tool_results_json,
            approval_status="pending",
            created_at=datetime.now(timezone.utc),
        )
    )

    # Log send event
    await db.execute(
        conversation_events.insert().values(
            id=uuid.uuid4(),
            clinic_id=lead["clinic_id"],
            lead_id=lead_id,
            event_type="message_sent",
            message_content=final_text,
            channel="whatsapp",
            hour_of_day=now.hour,
            day_of_week=now.weekday(),
            response_time_ms=response_time_ms,
        )
    )
    await db.commit()

    return AgentResponse(
        text=final_text,
        lead_id=lead_id,
        should_escalate=should_escalate,
        tool_calls_made=[tc["name"] for tc in all_tool_calls] if all_tool_calls else None,
    )
