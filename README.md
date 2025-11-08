# Agentic AI PLC Platform

## Overview
This repository hosts a multi-agent workflow for building PLC (Programmable Logic Controller) automation assets end-to-end. Each agent is exposed through FastAPI services that share a common authentication layer, background task infrastructure (Celery + Redis), and persistence layer (PostgreSQL via SQLAlchemy). The system can run agents individually or orchestrate them as a full planning → coding → validation pipeline.

## Core Components
- **FastAPI gateway (`server.py`)** – Aggregates all agent routers under `/api/v1` and `/auth` namespaces and exposes OpenAPI docs.
- **Planning agent (`planning_agent/`)** – Gathers domain requirements, produces PLC planning artifacts, and stores progress as `Session` + `Job` rows.
- **Coding agent (`coding_agent/`)** – Generates PLC code (Structured Text first) using async workflows and iterative feedback.
- **Validation & debugging agent (`validation_debugging/`)** – Runs NuSMV-backed checks, surfaces counterexamples, and iterates on fixes.
- **Full pipeline orchestrator (`full_pipeline/`)** – Chains the three agents, tracks cross-stage progress, and surfaces consolidated state.
- **Shared infrastructure (`shared/`)** – Authentication, database models, Celery wiring, WebSocket manager, and reusable utilities.

## Architecture at a Glance
```
┌──────────┐     HTTP/WS      ┌────────────┐
│  Client  │ ◀──────────────▶ │  FastAPI   │
└──────────┘                  │  (server)  │
        ▲                     └─────┬──────┘
        │  Redis Pub/Sub             │ REST per agent
        │                            │
        │                    ┌───────▼────────┐
        │      Celery Tasks  │ Planning Agent │
        │      & results     ├────────────────┤
        │                    │  Coding Agent  │
        │                    ├────────────────┤
        │                    │ Validation     │
        │                    │  Agent         │
        │                    ├────────────────┤
        │                    │ Full Pipeline  │
        │                    └───────┬────────┘
        │                            │
        │         SQLAlchemy Async    │
        │                            ▼
        │                       PostgreSQL
        └───────────────────────────────
```

## Directory Layout
- `server.py` – Main FastAPI entrypoint.
- `planning_agent/`, `coding_agent/`, `validation_debugging/`, `full_pipeline/` – Agent-specific models, routes, tasks.
- `shared/` – `auth.py`, `database.py`, `celery_app.py`, `websocket_manager.py`, etc.
- `alembic/` – Database migrations (`alembic.ini` config alongside).
- `docker-compose.yml` – Postgres + Redis + worker services for local orchestration.
- `notes.txt` – Scratchpad for outstanding TODOs and roadmap.

## Prerequisites
- Python 3.10+
- PostgreSQL 15+ (or use the Docker service)
- Redis 7+ (or use the Docker service)
- Access to LLM / tool APIs you plan to enable (OpenAI, Google, Groq, Tavily, etc.)

## Environment Variables
Create a `.env` at the project root and define at minimum:

```
DATABASE_URL=postgresql+asyncpg://plc_user:plc_password@localhost:5432/plc_db
DATABASE_URL_SYNC=postgresql+psycopg2://plc_user:plc_password@localhost:5432/plc_db
REDIS_URL=redis://localhost:6379/0
JWT_SECRET_KEY=change-me
ACCESS_TOKEN_EXPIRE_MINUTES=30
REFRESH_TOKEN_EXPIRE_DAYS=7

# Optional LLM/tool integrations
OPENAI_API_KEY=
GOOGLE_API_KEY=
GROQ_API_KEY=
TAVILY_API_KEY=
```

Additional knobs are available in `shared/database.Settings` (NuSMV timeouts, LangGraph limits, etc.) and `configuration.py` (API key validation).

## Local Setup
1. **Create virtual environment**
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   ```
2. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```
3. **Start backing services**
   - Easiest path: `docker compose up postgres redis` (or `docker compose up` to include workers).
   - Manual alternative: run local Postgres + Redis and ensure URLs in `.env` match.
4. **Run database migrations**
   ```bash
   alembic upgrade head
   ```
5. **Launch the API**
   ```bash
   uvicorn server:app --reload --host 0.0.0.0 --port 8000
   ```
6. **Start background workers** (separate shells)
   ```bash
   celery -A shared.celery_app worker --loglevel=info
   celery -A shared.celery_app beat --loglevel=info  # optional scheduling
   ```

Interactive API docs will be available at `http://localhost:8000/docs` once the server is up.

## Authentication Workflow
- `POST /auth/signup` – Create a user (stored in `users` table).
- `POST /auth/login` – Returns access + refresh tokens (Bearer scheme).
- `POST /auth/refresh` – Rotate access/refresh tokens.
- `POST /auth/logout` – Blacklists provided tokens via Redis.
- `GET /auth/me` – Inspect current user context.

All agent routes require a valid access token via the `Authorization: Bearer <token>` header.

## Agent Endpoints (abbreviated)
- Planning service (`/api/v1/planning`)
  - `POST /sessions` – start a planning workflow.
  - `GET /sessions/{session_id}` – poll state.
  - `POST /sessions/{session_id}/respond` – provide answers for follow-up questions.
  - `WS /ws/{user_id}` – receive progress events.
- Coding service (`/api/v1/coding`)
  - `POST /sessions` – kick off code generation.
  - `GET /sessions/{session_id}` – check status + artifacts.
  - `POST /sessions/{session_id}/feedback` – send human feedback for the loop.
  - `WS /ws/{user_id}` – streaming updates.
- Validation service (`/api/v1/validation`)
  - `POST /sessions` – start NuSMV validation loop.
  - `GET /sessions/{session_id}` – fetch validation reports.
  - `POST /sessions/{session_id}/feedback` – provide extra hints or corrections.
  - `WS /ws/{user_id}` – watch progress + counterexample uploads.
- Full pipeline (`/pipeline`)
  - `POST /sessions` – create a cross-agent pipeline run.
  - `GET /sessions/{pipeline_session_id}` – check pipeline state.
  - `POST /sessions/{pipeline_session_id}/resume` – continue after resolving blockers.
  - `WS /ws/{user_id}` – unified progress stream.

## Background Tasks & State Management
- Celery workers execute long-running agent workflows and push status updates into the `jobs` table.
- `shared.websocket_manager` fans out updates to subscribed WebSocket clients per user id.
- `Session` rows track per-agent state machines, while `Job` rows align with Celery tasks for auditing.
- Alembic manages schema migrations; ensure database URLs in `.env` align with both async (runtime) and sync (migrations) engines.

## Testing & Tooling
- Unit and async tests can be run with `pytest` / `pytest -k <pattern>`.
- Example agent tests live under each agent's `test/` folder.
- Use `watchdog`, `plotly`, `pandas`, etc., as needed for local diagnostics or visualization.

## Troubleshooting
- **Database connection errors** – confirm Postgres is reachable and `.env` variables align with the Celery + API shells.
- **Redis auth issues** – ensure the Redis URL lacks credentials unless configured.
- **NuSMV path problems** – set `NUSMV_BIN` (or similar) in `.env` to tell validation tasks where to find the binary.
- **Token failures** – verify `JWT_SECRET_KEY` and time sync; check Redis for lingering blacklist entries during development.

---
Feel free to add more focused docs (e.g., per-agent READMEs, ADRs) under a future `docs/` directory as the platform evolves.
