# CLAUDE.md

## Commands

```bash
pip install -r requirements.txt
uvicorn src.main:app --reload --port 8000
python -m pytest tests/ -v
alembic upgrade head
alembic revision --autogenerate -m "description"
python scripts/seed_clinic.py
celery -A src.tasks.celery_app.celery_app worker --beat -l info
python scripts/load_test.py --leads 500 --concurrency 50
```

## Architecture

WhatsApp → Twilio → `POST /webhook/twilio` → `run_agent()` → `should_auto_send()` → either Twilio directly (high confidence) or Slack for human Approve/Edit/Reject → `POST /webhook/slack` → Twilio → patient.

### Directory structure

```
src/
  agent/
    engine.py       # run_agent() — core Claude loop (MAX_HISTORY=20, MAX_TOOL_ROUNDS=5)
    state.py        # 9-state FSM + is_valid_transition() + infer_state_from_tool_call()
    tools.py        # 4 tool defs + handlers: score_lead, suggest_appointment, confirm_appointment, escalate
    prompts.py      # load_system_prompt(clinic) — injects {{variables}} into prompts/system_prompt.md
  approval/
    router.py       # should_auto_send(text, tool_calls, turn) -> (bool, float)
    slack.py        # Block Kit drafts, modals, escalation alerts
  channels/
    adapter.py      # parse_twilio_payload() -> InboundMessage
    twilio.py       # send_whatsapp_message(), validate_twilio_signature()
  webhooks/
    twilio_webhook.py   # POST /webhook/twilio — rate limit → dedup MessageSid → create job → .delay()
    slack_webhook.py    # POST /webhook/slack — handles Approve/Edit/Reject callbacks
    metrics_webhook.py  # GET /api/metrics/{clinic_id}
    debug_webhook.py    # GET /debug/job/{id}, GET /debug/jobs, POST /debug/job/{id}/retry
  dashboard/router.py   # GET /dashboard, /api/dashboard/*
  scheduling/
    calendar.py     # find_available_slots() — scores slots by preference, top 3
    reminders.py    # async run_reminder_loop() — 48h/24h/2h reminders, expires stale holds
  tasks/
    celery_app.py   # Celery + Beat + queue config (default + dead_letter queues)
    agent.py        # process_inbound_message Celery task — idempotent, retryable, DLQ
    job_store.py    # async CRUD helpers for celery_jobs table
    reminders.py    # Sync Celery tasks: process_reminders (15min), expire_holds (5min)
  observability/
    logging.py      # JSONFormatter — setup_logging() (respects LOG_LEVEL env var), get_logger(name)
    metrics.py      # get_funnel_metrics, get_tool_metrics, get_revenue_metrics, get_daily_series, get_sla_metrics
  tracking/revenue.py   # advance_funnel_stage(), log_revenue_event()
  rate_limit.py     # check_rate_limit(phone) — 10/hr per phone + 100/min global (Redis)
  config.py         # Pydantic BaseSettings — always use get_settings(), never instantiate directly. Fields: environment, log_level
  database.py       # AsyncSession factory, get_db() FastAPI dependency
  models.py         # SQLAlchemy Core table definitions (no ORM declarative)
  main.py           # FastAPI app + lifespan + routers + HTTP logging middleware
prompts/system_prompt.md  # Agent persona template with {{variable}} placeholders
scripts/seed_clinic.py    # Insert test clinic with Mon–Sat 9–5 slots
scripts/load_test.py      # Async load test: simulates N leads, reports p50/p95/p99 + success rate
alembic/versions/
  001_initial_schema.py          # clinics, leads, conversations, appointments, conversation_events
  002_reliability_and_metrics.py # processed_message_ids, confidence_score column, indices
```

## Database schema (SQLAlchemy Core, UUID PKs)

**`clinics`** — one row per tenant. Key fields: `twilio_number`, `slack_webhook_url`, `slack_channel_id`, `available_slots` (JSONB `{"monday": ["09:00", ...], ...}`).

**`leads`** — unique on `(clinic_id, phone_number)`. Tracks `procedure_interest`, `has_insurance`, `urgency`, `funnel_stage` (inquiry→qualified→appointment_suggested→booked→reminded→showed_up→no_show→cancelled), `conversation_state`.

**`conversations`** — full message + tool call history. Fields: `role`, `content`, `tool_calls` (JSONB), `tool_results` (JSONB), `approval_status` (pending/approved/edited/rejected/auto_sent), `approved_content`, `confidence_score`. Index on `(lead_id, created_at)`.

**`appointments`** — `status` (suggested/confirmed/cancelled), `hold_expires_at` (now+2h on suggest), `reminder_stage` (0–3). Index on `(clinic_id, appointment_date, status)`.

**`conversation_events`** — analytics log: `event_type`, `revenue_attributed_inr`, `response_time_ms`, `hour_of_day`, `day_of_week`.

**`processed_message_ids`** — Twilio `MessageSid` dedup table (webhook-level idempotency).

**`celery_jobs`** — one row per dispatched task. `status`: pending→running→completed (or →failed→dead). `payload` stores original args for re-trigger. `attempt` increments on each retry. Index on `(lead_id)` and `(status)`. Migration: `003_celery_jobs.py`.

## Agent loop (`src/agent/engine.py`)

`async run_agent(lead_id, incoming_message, db) -> AgentResponse`

1. Load lead + clinic, reconstruct last 20 messages (preserving tool_use/tool_result blocks)
2. Inject clinic vars into system prompt; save user message + log `message_received`
3. Loop ≤5 rounds: call Claude (`claude-sonnet-4-20250514`) → execute tool calls → advance FSM via `infer_state_from_tool_call()` → break if no tools
4. Save assistant message + tool payloads; log `message_sent` with response time
5. Return `AgentResponse(text, lead_id, should_escalate, tool_calls_made, confidence_score)`

## State machine (`src/agent/state.py`)

| State | Valid next states |
| --- | --- |
| GREETING | NEED_ID |
| NEED_ID | IMPLANT_EDUCATE, SUGGEST_APPOINTMENT, GENERIC_QUALIFY, ESCALATE |
| IMPLANT_EDUCATE | INSURANCE_CHECK, SUGGEST_APPOINTMENT, ESCALATE |
| INSURANCE_CHECK | SUGGEST_APPOINTMENT, ESCALATE |
| SUGGEST_APPOINTMENT | CONFIRM_BOOKING, ESCALATE |
| CONFIRM_BOOKING | CONVERSATION_COMPLETE |
| GENERIC_QUALIFY | SUGGEST_APPOINTMENT, CONFIRM_BOOKING, ESCALATE |
| ESCALATE | *(terminal)* |
| CONVERSATION_COMPLETE | *(terminal)* |

State stored on `leads.conversation_state`. Advances automatically via tool calls — agent never sets it directly.

## Tools (`src/agent/tools.py`)

- **`score_lead`** — updates lead fields + sets `funnel_stage=qualified`. Does NOT change state. Call at NEED_ID (with `has_insurance=null`) and again after INSURANCE_CHECK.
- **`suggest_appointment`** — calls `find_available_slots()`, creates ≤3 rows with `status=suggested` + 2h hold. Returns `[{slot_id, date, time, display}]`.
- **`confirm_appointment`** — `SELECT FOR UPDATE` row-lock, sets slot to confirmed, cancels other holds, sets `funnel_stage=booked`.
- **`escalate`** — sets `conversation_state=ESCALATE`, logs event.

## Approval routing (`src/approval/router.py`)

`should_auto_send()` returns `(auto_send, confidence_score)`:

| Condition | Result |
| --- | --- |
| escalate tool called | False, 0.0 |
| ₹ price in response | False, 0.3 |
| first turn | False, 0.7 |
| response > 300 chars | False, 0.6 |
| confirm_appointment called | True, 0.95 |
| suggest_appointment called | True, 0.90 |
| default | True, 0.85 |

Slack webhook (`/webhook/slack`): **Approve** → send to Twilio + mark `approved`; **Edit** → modal → send edited + mark `edited`; **Reject** → mark `rejected`. Verifies HMAC-SHA256 signature (±5 min).

## Key patterns

- **Config**: Always `from src.config import get_settings` — never instantiate `Settings()`. Must be patched in tests that import `engine.py`.
- **DB**: SQLAlchemy Core (no ORM). Async everywhere except Celery tasks (use psycopg2 sync session).
- **Rate limiting**: `src/rate_limit.py` checks two Redis counters before any DB work — 10 msg/hr per phone (`ratelimit:phone:{phone}`), 100 msg/min global (`ratelimit:global`). Returns 429 on breach.
- **Background tasks**: Twilio webhook creates a `celery_jobs` row (idempotency key = `job_id`), then dispatches via `.delay()`. Task checks `job.status == completed` at start and skips if true — safe on retry. `acks_late=True`, `max_retries=3`, `task_reject_on_worker_lost=True`. On `MaxRetriesExceededError`, job marked `dead` + Slack DLQ alert sent. Dead jobs visible at `GET /debug/jobs?status=dead` and re-triggerable via `POST /debug/job/{id}/retry`.
- **Trace ID**: `job_id` doubles as `trace_id`. Logged at task start/fail (`trace_id` field in JSON log), surfaced in Slack drafts and escalation alerts as a context block, and logged alongside every Twilio send (`twilio_sid` + `trace_id`).
- **SLA metrics**: `GET /api/metrics/{clinic_id}` now includes a `sla` key: `success_rate_pct`, `avg_processing_ms`, `retry_rate_pct`, `total_jobs` — sourced from `celery_jobs`.
- **Idempotency**: Insert `MessageSid` into `processed_message_ids` before processing; reject duplicates.
- **Slot races**: `confirm_appointment` uses `SELECT FOR UPDATE`; `find_available_slots` uses `SKIP LOCKED`.
- **Multi-tenancy**: All rows scoped by `clinic_id`. System prompt rebuilt per request with clinic variables.

## Environment variables (`.env`)

Copy `.env.dev.example` → `.env` for local work, `.env.prod.example` → `.env` on the server.

```
DATABASE_URL=postgresql+asyncpg://user:pass@localhost:5432/dental_agent
ANTHROPIC_API_KEY=sk-ant-...
TWILIO_ACCOUNT_SID=ACxxxxx
TWILIO_AUTH_TOKEN=xxxxx
SLACK_SIGNING_SECRET=xxxxx
SLACK_BOT_TOKEN=xoxb-xxxxx
APP_BASE_URL=http://localhost:8000
REDIS_URL=redis://localhost:6379/0
ENVIRONMENT=development          # development | staging | production
LOG_LEVEL=INFO                   # DEBUG in dev, INFO in prod
```

`alembic.ini` has a hardcoded `sqlalchemy.url` — keep it in sync with `DATABASE_URL` but use `+psycopg2` (not `+asyncpg`).

## Testing

```python
@patch("src.agent.engine.get_settings")   # patch before module-level import runs
@patch("src.agent.engine.AsyncAnthropic")
async def test_something(mock_anthropic, mock_settings): ...
```

- `test_state.py` — pure FSM logic, no mocks
- `test_tools.py` — mocks DB session
- `test_agent_loop.py` — mocks Anthropic API + DB

## System prompt

`prompts/system_prompt.md` is the agent persona template (loaded by `src/agent/prompts.py`, `{{variables}}` injected per clinic at runtime). The root-level `../CLAUDE.md` is the source-of-truth for the agent persona — **not** a Claude Code config.
