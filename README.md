# Mini-CRM & Agentic AI Lead Processor

CRM backend built with **FastAPI**, **PostgreSQL (SQLAlchemy 2.0 + Alembic)**, **Redis** (pipeline analytics caching), **Celery**, and a **3-Step Agentic AI Lead Triage Pipeline**.

## Agentic Workflow

```mermaid
flowchart LR
    Inbound["Raw Lead / Email"] -->|POST /api/v1/leads/triage| API["FastAPI CRM API"]
    API -->|Dispatch| Celery["Celery Worker"]
    Celery --> S1["Step 1: EntityExtractionAgent"]
    S1 --> S2["Step 2: QualificationScoringAgent"]
    S2 --> S3["Step 3: OutreachDraftAgent"]
    S3 -->|Save DealLead + ActivityLog| Postgres["PostgreSQL"]
    S3 -->|Invalidate Summary Cache| Redis["Redis"]
```

## Key Features

- **3-Step Agentic AI Pipeline:** Runs entity extraction (`contact_name`, `company`, `email`, `phone`, `budget_usd`, `timeline`), qualification scoring (`0–100`, `intent`, CRM `stage`, `missing_info`), and personalized outreach drafting with step-by-step execution trace (`agent_trace`).
- **Pluggable LLM / Zero-Key Demo Mode:** Uses OpenAI (`OPENAI_API_KEY`) or Gemini (`GEMINI_API_KEY`) when configured, or falls back cleanly to a deterministic multi-step agent so clients can verify everything locally without API keys.
- **CRM Pipeline & Audit Timeline:** Track stage transitions (`PATCH /api/v1/leads/{id}/stage`), filter leads (`stage`, `intent`, `min_score`), and inspect chronological `ActivityLog` entries.
- **Redis Pipeline Analytics Cache:** `GET /api/v1/pipeline/summary` returns `X-Cache: HIT` / `MISS` headers and automatically invalidates on new AI triage completions or manual stage updates.

## Quick Start (Docker Compose)

```bash
cp .env.example .env
docker compose up --build
```

## Local Run (No Docker Needed)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pytest -v
uvicorn app.main:app --host 127.0.0.1 --port 8001
```

Open `http://127.0.0.1:8001/` for the interactive CRM & AI Triage dashboard or `http://127.0.0.1:8001/docs` for Swagger UI.
