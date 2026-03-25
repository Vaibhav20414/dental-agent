# Dental Agent

A WhatsApp-based AI agent that handles inbound implant consultation inquiries for dental clinics. It qualifies leads, answers objections, suggests appointment slots, and books free consultations — with every AI response reviewed by a human via Slack before reaching the patient.

## What it does

1. **Patient messages the clinic on WhatsApp** → Twilio receives it and hits the webhook
2. **Claude runs the conversation** → follows a state machine (greeting → qualification → education → booking) and calls tools to score leads, suggest slots, confirm appointments, or escalate
3. **Every AI draft goes to Slack** → staff approve, edit, or reject before the message is sent
4. **Appointment is booked** → patient gets a confirmation with clinic address, staff see a booking alert
5. **Reminders fire automatically** → 48h, 24h, and 2h before the appointment via WhatsApp

## Architecture

```
Twilio WhatsApp
      │
      ▼
POST /webhook/twilio
      │ (BackgroundTask)
      ▼
Agent Engine (Claude claude-sonnet-4-20250514)
  ├── score_lead tool       → updates lead funnel stage
  ├── suggest_appointment   → reserves slots with 2h hold
  ├── confirm_appointment   → locks booking, cancels other holds
  └── escalate              → hands off to human
      │
      ▼
Slack approval (Block Kit)
  ├── Approve → send via Twilio
  ├── Edit    → modal → send edited text
  └── Reject  → mark rejected, no send

Background loop (every 15 min)
  ├── Send reminder messages (48h / 24h / 2h before appointment)
  └── Expire unconfirmed slot holds
```

## Stack

- **FastAPI** — async web framework
- **Anthropic SDK** — Claude claude-sonnet-4-20250514 with tool-use
- **PostgreSQL** — via SQLAlchemy Core (no ORM) + asyncpg
- **Alembic** — async database migrations
- **Twilio** — WhatsApp inbound/outbound
- **Slack** — human-in-the-loop approval via Block Kit
- **Pydantic Settings** — config from `.env`

## Database tables

| Table | Purpose |
|---|---|
| `clinics` | Multi-tenant clinic config (name, doctor, Twilio number, Slack channel, slot JSON, pricing) |
| `leads` | Patient records with conversation state and funnel stage |
| `conversations` | Full message history including tool calls/results (JSONB) |
| `appointments` | Booked and suggested slots with hold expiry |
| `conversation_events` | Analytics events for revenue attribution and data flywheel |

## Setup

### 1. Prerequisites

- Docker (for PostgreSQL)
- ngrok (to expose local webhooks)
- Twilio account with WhatsApp sandbox
- Slack app with bot token + signing secret
- Anthropic API key

### 2. Database

```bash
docker run -d --name dental-pg -p 5432:5432 \
  -e POSTGRES_USER=user -e POSTGRES_PASSWORD=pass -e POSTGRES_DB=dental_agent \
  postgres:16
```

### 3. Environment

```bash
cp .env.example .env
# fill in all values
```

### 4. Run migrations and seed

```bash
cd dental-agent
alembic upgrade head
python scripts/seed_clinic.py
```

### 5. Start the server

```bash
uvicorn src.main:app --reload
```

### 6. Expose webhooks

```bash
ngrok http 8000
```

Configure in Twilio: `https://<ngrok-url>/webhook/twilio`
Configure in Slack app: `https://<ngrok-url>/webhook/slack`

## Testing

```bash
pytest tests/ -v
```

To run a single test file:
```bash
pytest tests/test_state.py -v
```

## Conversation states

```
GREETING → NEED_ID → IMPLANT_EDUCATE → INSURANCE_CHECK → SUGGEST_APPOINTMENT → CONFIRM_BOOKING → CONVERSATION_COMPLETE
                   ↘ SUGGEST_APPOINTMENT (fast-booking path)
                   ↘ GENERIC_QUALIFY (non-implant)
                   → ESCALATE (any state)
```

Intent priority when multiple signals in one message: `BOOKING > OBJECTION HANDLING > INFORMATION > GREETING`

## Multi-tenant

Each clinic has its own row in the `clinics` table with its own Twilio number, Slack webhook, doctor name, pricing, and slot availability JSON. The system prompt is injected with clinic-specific variables per request.

## Slot availability

Slots are configured as JSON on the clinic record (no Google Calendar integration in MVP). Suggested appointments get a 2-hour hold; unconfirmed holds are expired by the background loop.
