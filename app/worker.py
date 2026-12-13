import json

from celery import Celery

from app.agents.lead_processor import run_lead_triage_agent
from app.config import get_settings
from app.database import SessionLocal
from app.models import ActivityLog, DealLead
from app.redis_client import get_redis, invalidate_pipeline_cache

settings = get_settings()

celery_app = Celery(
    "mini_crm_worker",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_always_eager=settings.celery_task_always_eager,
    task_eager_propagates=True,
    timezone="UTC",
)


@celery_app.task(name="process_crm_lead_task", bind=True, max_retries=2)
def process_crm_lead_task(self, lead_id: str) -> dict[str, object]:
    """Run the 3-step Agentic AI pipeline on an inbound CRM lead."""
    db = SessionLocal()
    redis_client = None
    try:
        redis_client = get_redis()
    except Exception:
        redis_client = None

    try:
        lead = db.get(DealLead, lead_id)
        if not lead:
            return {"lead_id": lead_id, "status": "not_found"}

        lead.processing_status = "processing"
        db.commit()

        result = run_lead_triage_agent(lead.raw_inquiry, settings)
        entities = result["entities"]
        qual = result["qualification"]

        lead.contact_name = entities.get("contact_name")
        lead.company = entities.get("company")
        lead.email = entities.get("email")
        lead.phone = entities.get("phone")
        lead.budget_usd = entities.get("budget_usd")
        lead.timeline = entities.get("timeline")
        lead.requested_services = entities.get("requested_services")

        lead.intent = str(qual.get("intent") or "early_exploration")
        lead.score = int(qual.get("score") or 0)
        lead.stage = str(qual.get("stage") or "discovery")
        lead.ai_summary = qual.get("ai_summary")
        lead.suggested_reply = result["suggested_reply"]
        lead.ai_provider = result["provider_used"]
        lead.missing_info_json = json.dumps(qual.get("missing_info") or [])
        lead.agent_trace_json = json.dumps(result["agent_trace"])
        lead.processing_status = "completed"

        db.add(
            ActivityLog(
                lead_id=lead.id,
                event_type="ai_triage_completed",
                actor=f"agent:{result['provider_used']}",
                detail=(
                    f"Scored {lead.score}/100 ({lead.intent}) and routed to stage '{lead.stage}'."
                ),
            )
        )
        db.commit()

        if redis_client:
            invalidate_pipeline_cache(redis_client)

        return {"lead_id": lead.id, "status": "completed", "score": lead.score, "stage": lead.stage}
    except Exception as exc:
        db.rollback()
        failed = db.get(DealLead, lead_id)
        if failed:
            failed.processing_status = "failed"
            db.add(
                ActivityLog(
                    lead_id=failed.id,
                    event_type="ai_triage_failed",
                    actor="system",
                    detail=str(exc)[:400],
                )
            )
            db.commit()
        raise
    finally:
        db.close()
