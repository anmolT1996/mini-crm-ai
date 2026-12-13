from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response, status
from fastapi.responses import HTMLResponse
from sqlalchemy import select, text
from sqlalchemy.orm import Session, selectinload

from app import database
from app.config import Settings, get_settings
from app.database import Base, get_db
from app.models import ActivityLog, DealLead
from app.redis_client import (
    get_cached_pipeline,
    get_redis,
    invalidate_pipeline_cache,
    set_cached_pipeline,
)
from app.schemas import (
    HealthResponse,
    LeadDetailResponse,
    LeadSummaryResponse,
    LeadTriageRequest,
    PipelineSummaryResponse,
    StageUpdateRequest,
)
from app.worker import process_crm_lead_task


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Create database tables on startup."""
    Base.metadata.create_all(bind=database.engine)
    yield


app = FastAPI(
    title="Mini-CRM & Agentic AI Lead Processor",
    description=(
        "FastAPI + PostgreSQL + Redis + Celery CRM backend featuring a 3-step Agentic AI "
        "lead extraction, qualification/scoring, and outreach drafting workflow."
    ),
    version="1.0.0",
    lifespan=lifespan,
)


def verify_api_key(
    x_api_key: str = Header(..., alias="X-API-Key", description="Demo key: demo-secret-key"),
    settings: Settings = Depends(get_settings),
) -> str:
    if x_api_key != settings.api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid X-API-Key header.",
        )
    return x_api_key


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def crm_demo_dashboard() -> str:
    """Interactive Mini-CRM & Agentic AI verification UI."""
    return """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Mini-CRM &amp; Agentic AI Lead Processor</title>
  <style>
    body { font-family: system-ui, -apple-system, sans-serif; max-width: 1020px; margin: 32px auto; padding: 0 20px; background: #f8fafc; color: #0f172a; }
    .grid { display: grid; grid-template-columns: 1.1fr 1fr; gap: 18px; }
    .card { background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 18px; margin-bottom: 18px; }
    textarea, input, select { width: 100%; padding: 9px; border: 1px solid #cbd5e1; border-radius: 6px; box-sizing: border-box; font-family: inherit; }
    button { background: #0f766e; color: #fff; border: 0; padding: 9px 14px; border-radius: 6px; font-weight: 600; cursor: pointer; margin-right: 6px; margin-top: 10px; }
    button.secondary { background: #475569; }
    table { width: 100%; border-collapse: collapse; font-size: 0.9rem; }
    th, td { text-align: left; padding: 8px; border-bottom: 1px solid #e2e8f0; }
    .badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.78rem; font-weight: 600; background: #e0f2fe; color: #0369a1; }
    pre { background: #0f172a; color: #e2e8f0; padding: 12px; border-radius: 8px; overflow-x: auto; font-size: 0.82rem; white-space: pre-wrap; }
    a { color: #0f766e; font-weight: 600; text-decoration: none; }
  </style>
</head>
<body>
  <div class="card">
    <h1 style="margin-top:0;">Mini-CRM &amp; Agentic AI Lead Processor</h1>
    <p>Submit a raw inbound inquiry below to run the 3-step AI Agent (<strong>Extract &rarr; Score &rarr; Draft Reply</strong>) via Celery, store in Postgres, and cache pipeline metrics in Redis. <a href="/docs">Open Swagger /docs</a></p>
    <div style="margin-bottom:8px;">
      <button class="secondary" onclick="fillSample('high')">Sample: High-Intent Buyer</button>
      <button class="secondary" onclick="fillSample('vague')">Sample: Missing Info</button>
      <button class="secondary" onclick="fillSample('spam')">Sample: Spam Filter</button>
    </div>
    <textarea id="inquiry" rows="4">Hi, I'm Priya Nair from Zenith Logistics (priya@zenithlogistics.in, +91-9820112233). We need a custom FastAPI + PostgreSQL CRM with automated WhatsApp/email lead follow-ups. Budget is around $4,500 and we want to launch within 3 weeks.</textarea>
    <div style="display:flex; gap:10px; align-items:center; margin-top:8px;">
      <input id="apiKey" value="demo-secret-key" style="max-width:220px;" />
      <button onclick="submitInquiry()" style="margin-top:0;">Run AI Triage Agent</button>
      <button class="secondary" onclick="loadPipeline()" style="margin-top:0;">Refresh CRM</button>
    </div>
  </div>

  <div class="grid">
    <div class="card">
      <h3 style="margin-top:0;">CRM Pipeline (<span id="cacheTag">-</span>)</h3>
      <div id="stats" style="margin-bottom:12px; font-size:0.9rem;"></div>
      <table>
        <thead><tr><th>Company / Contact</th><th>Score</th><th>Stage</th><th>Budget</th></tr></thead>
        <tbody id="leadRows"></tbody>
      </table>
    </div>
    <div class="card">
      <h3 style="margin-top:0;">Selected Lead &amp; Agent Trace</h3>
      <pre id="detail">Submit or click a lead to inspect extracted fields, 3-step agent trace, and drafted follow-up reply...</pre>
    </div>
  </div>

  <script>
    const samples = {
      high: "Hi, I'm Priya Nair from Zenith Logistics (priya@zenithlogistics.in, +91-9820112233). We need a custom FastAPI + PostgreSQL CRM with automated WhatsApp/email lead follow-ups. Budget is around $4,500 and we want to launch within 3 weeks.",
      vague: "Hello, we are looking for someone to build an AI chatbot and web scraper for our sales team. Please share your rates.",
      spam: "Congratulations! Claim our crypto giveaway or buy followers and SEO backlinks for $99 today!"
    };
    function fillSample(k) { document.getElementById('inquiry').value = samples[k]; }
    function headers() { return { 'Content-Type': 'application/json', 'X-API-Key': document.getElementById('apiKey').value }; }

    async function submitInquiry() {
      const res = await fetch('/api/v1/leads/triage', {
        method: 'POST',
        headers: headers(),
        body: JSON.stringify({ raw_inquiry: document.getElementById('inquiry').value, source: 'demo_ui' })
      });
      const lead = await res.json();
      if (!res.ok) { document.getElementById('detail').textContent = JSON.stringify(lead, null, 2); return; }
      await new Promise(r => setTimeout(r, 300));
      await loadPipeline();
      await inspectLead(lead.id);
    }

    async function loadPipeline() {
      const [sumRes, listRes] = await Promise.all([
        fetch('/api/v1/pipeline/summary', { headers: headers() }),
        fetch('/api/v1/leads', { headers: headers() })
      ]);
      document.getElementById('cacheTag').textContent = 'Redis ' + (sumRes.headers.get('X-Cache') || '-');
      const sum = await sumRes.json();
      const leads = await listRes.json();
      document.getElementById('stats').textContent =
        `Leads: ${sum.total_leads} | Avg Score: ${sum.average_score} | Pipeline: $${sum.total_pipeline_usd}`;
      document.getElementById('leadRows').innerHTML = leads.map(l =>
        `<tr style="cursor:pointer" onclick="inspectLead('${l.id}')">
          <td><strong>${l.company || l.contact_name || 'Unknown'}</strong><br><small>${l.intent}</small></td>
          <td>${l.score}/100</td>
          <td><span class="badge">${l.stage}</span></td>
          <td>${l.budget_usd ? '$' + l.budget_usd : '-'}</td>
        </tr>`
      ).join('');
    }

    async function inspectLead(id) {
      const res = await fetch(`/api/v1/leads/${id}`, { headers: headers() });
      const data = await res.json();
      document.getElementById('detail').textContent = JSON.stringify(data, null, 2);
    }
    loadPipeline();
  </script>
</body>
</html>"""


@app.get("/health", response_model=HealthResponse, tags=["Health"])
def health_check(
    db: Session = Depends(get_db),
    redis_client=Depends(get_redis),
    settings: Settings = Depends(get_settings),
) -> HealthResponse:
    """Verify database, Redis, and active AI provider mode."""
    db_status = "ok"
    redis_status = "ok"
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        db_status = "error"

    try:
        redis_client.ping()
    except Exception:
        redis_status = "error"

    if settings.openai_api_key.strip():
        ai_mode = f"openai:{settings.openai_model}"
    elif settings.gemini_api_key.strip():
        ai_mode = f"gemini:{settings.gemini_model}"
    else:
        ai_mode = "deterministic_agent"

    overall = "healthy" if db_status == "ok" and redis_status == "ok" else "degraded"
    return HealthResponse(
        status=overall,
        database=db_status,
        redis=redis_status,
        ai_mode=ai_mode,
        environment=settings.environment,
    )


@app.post(
    "/api/v1/leads/triage",
    response_model=LeadSummaryResponse,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["CRM Leads"],
    dependencies=[Depends(verify_api_key)],
)
def triage_inbound_lead(
    payload: LeadTriageRequest,
    db: Session = Depends(get_db),
) -> DealLead:
    """Create a CRM lead and trigger the 3-step Agentic AI workflow in Celery."""
    lead = DealLead(
        raw_inquiry=payload.raw_inquiry.strip(),
        source=payload.source.strip(),
        processing_status="queued",
    )
    db.add(lead)
    db.flush()
    db.add(
        ActivityLog(
            lead_id=lead.id,
            event_type="lead_created",
            actor="api",
            detail=f"Inbound inquiry received from source '{lead.source}'.",
        )
    )
    db.commit()
    db.refresh(lead)

    task = process_crm_lead_task.delay(lead.id)
    lead.celery_task_id = str(task.id)
    db.commit()
    db.refresh(lead)
    return lead


@app.get(
    "/api/v1/leads",
    response_model=list[LeadSummaryResponse],
    tags=["CRM Leads"],
    dependencies=[Depends(verify_api_key)],
)
def list_leads(
    stage: str | None = Query(default=None),
    intent: str | None = Query(default=None),
    min_score: int = Query(default=0, ge=0, le=100),
    db: Session = Depends(get_db),
) -> list[DealLead]:
    """List CRM leads with optional stage, intent, and minimum score filters."""
    stmt = select(DealLead).where(DealLead.score >= min_score)
    if stage:
        stmt = stmt.where(DealLead.stage == stage.strip())
    if intent:
        stmt = stmt.where(DealLead.intent == intent.strip())
    return list(db.scalars(stmt.order_by(DealLead.created_at.desc())).all())


@app.get(
    "/api/v1/leads/{lead_id}",
    response_model=LeadDetailResponse,
    tags=["CRM Leads"],
    dependencies=[Depends(verify_api_key)],
)
def get_lead_detail(
    lead_id: str,
    db: Session = Depends(get_db),
) -> LeadDetailResponse:
    """Fetch full CRM lead card, AI agent step trace, drafted reply, and activity timeline."""
    stmt = (
        select(DealLead)
        .options(selectinload(DealLead.activities))
        .where(DealLead.id == lead_id)
    )
    lead = db.scalars(stmt).first()
    if not lead:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found.")
    return LeadDetailResponse.from_orm_lead(lead)


@app.patch(
    "/api/v1/leads/{lead_id}/stage",
    response_model=LeadDetailResponse,
    tags=["CRM Leads"],
    dependencies=[Depends(verify_api_key)],
)
def update_lead_stage(
    lead_id: str,
    payload: StageUpdateRequest,
    db: Session = Depends(get_db),
    redis_client=Depends(get_redis),
) -> LeadDetailResponse:
    """Transition a CRM lead to a new pipeline stage and log the activity."""
    stmt = (
        select(DealLead)
        .options(selectinload(DealLead.activities))
        .where(DealLead.id == lead_id)
    )
    lead = db.scalars(stmt).first()
    if not lead:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found.")

    previous_stage = lead.stage
    lead.stage = payload.stage
    detail_msg = f"Stage moved from '{previous_stage}' to '{payload.stage}'."
    if payload.note:
        detail_msg += f" Note: {payload.note.strip()}"

    db.add(
        ActivityLog(
            lead_id=lead.id,
            event_type="stage_updated",
            actor="sales_rep",
            detail=detail_msg,
        )
    )
    db.commit()
    db.refresh(lead)
    invalidate_pipeline_cache(redis_client)

    updated = db.scalars(
        select(DealLead).options(selectinload(DealLead.activities)).where(DealLead.id == lead_id)
    ).first()
    return LeadDetailResponse.from_orm_lead(updated)


@app.get(
    "/api/v1/pipeline/summary",
    response_model=PipelineSummaryResponse,
    tags=["CRM Analytics"],
    dependencies=[Depends(verify_api_key)],
)
def get_pipeline_summary(
    response: Response,
    db: Session = Depends(get_db),
    redis_client=Depends(get_redis),
    settings: Settings = Depends(get_settings),
) -> PipelineSummaryResponse:
    """Return aggregated CRM funnel metrics using Redis cache-aside."""
    cached = get_cached_pipeline(redis_client)
    if cached:
        response.headers["X-Cache"] = "HIT"
        return PipelineSummaryResponse.model_validate(cached)

    leads = list(db.scalars(select(DealLead)).all())
    total_leads = len(leads)
    avg_score = round(sum(l.score for l in leads) / total_leads, 1) if total_leads else 0.0
    total_pipeline_usd = sum(
        l.budget_usd for l in leads if l.budget_usd and l.stage not in {"lost", "disqualified"}
    )

    counts_by_stage: dict[str, int] = {}
    counts_by_intent: dict[str, int] = {}
    for lead in leads:
        counts_by_stage[lead.stage] = counts_by_stage.get(lead.stage, 0) + 1
        counts_by_intent[lead.intent] = counts_by_intent.get(lead.intent, 0) + 1

    summary = PipelineSummaryResponse(
        total_leads=total_leads,
        average_score=avg_score,
        total_pipeline_usd=total_pipeline_usd,
        counts_by_stage=counts_by_stage,
        counts_by_intent=counts_by_intent,
    )
    set_cached_pipeline(redis_client, summary.model_dump(mode="json"), settings.cache_ttl_seconds)
    response.headers["X-Cache"] = "MISS"
    return summary
