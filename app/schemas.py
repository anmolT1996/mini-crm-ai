import json
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

CRMStage = Literal["new", "qualified", "discovery", "proposal_sent", "nurture", "won", "lost", "disqualified"]


class LeadTriageRequest(BaseModel):
    """Inbound raw lead message/email submitted to the AI triage pipeline."""

    raw_inquiry: str = Field(
        ...,
        min_length=10,
        max_length=5000,
        examples=[
            "Hi, I'm Priya Nair from Zenith Logistics (priya@zenithlogistics.in, +91-9820112233). "
            "We need a custom FastAPI + PostgreSQL CRM with automated WhatsApp/email lead follow-ups. "
            "Budget is around $4,500 and we want to launch within 3 weeks."
        ],
    )
    source: str = Field(default="web_form", max_length=64, examples=["inbound_email"])


class StageUpdateRequest(BaseModel):
    """Manual CRM pipeline stage transition request."""

    stage: CRMStage
    note: str | None = Field(default=None, max_length=500, examples=["Discovery call booked for Tuesday."])


class ActivityLogResponse(BaseModel):
    """Single CRM activity timeline entry."""

    id: int
    event_type: str
    actor: str
    detail: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class LeadSummaryResponse(BaseModel):
    """Compact CRM lead card for pipeline list views."""

    id: str
    source: str
    contact_name: str | None = None
    company: str | None = None
    email: str | None = None
    phone: str | None = None
    budget_usd: int | None = None
    timeline: str | None = None
    requested_services: str | None = None
    intent: str
    score: int
    stage: str
    processing_status: str
    ai_provider: str
    ai_summary: str | None = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class LeadDetailResponse(LeadSummaryResponse):
    """Full CRM lead record including AI drafted reply, missing questions, trace, and activities."""

    raw_inquiry: str
    suggested_reply: str | None = None
    missing_info: list[str] = []
    agent_trace: list[dict] = []
    activities: list[ActivityLogResponse] = []

    @classmethod
    def from_orm_lead(cls, lead) -> "LeadDetailResponse":
        return cls(
            id=lead.id,
            source=lead.source,
            raw_inquiry=lead.raw_inquiry,
            contact_name=lead.contact_name,
            company=lead.company,
            email=lead.email,
            phone=lead.phone,
            budget_usd=lead.budget_usd,
            timeline=lead.timeline,
            requested_services=lead.requested_services,
            intent=lead.intent,
            score=lead.score,
            stage=lead.stage,
            processing_status=lead.processing_status,
            ai_provider=lead.ai_provider,
            ai_summary=lead.ai_summary,
            suggested_reply=lead.suggested_reply,
            missing_info=json.loads(lead.missing_info_json or "[]"),
            agent_trace=json.loads(lead.agent_trace_json or "[]"),
            created_at=lead.created_at,
            updated_at=lead.updated_at,
            activities=[ActivityLogResponse.model_validate(a) for a in lead.activities],
        )


class PipelineSummaryResponse(BaseModel):
    """Aggregated CRM funnel analytics cached in Redis."""

    total_leads: int
    average_score: float
    total_pipeline_usd: int
    counts_by_stage: dict[str, int]
    counts_by_intent: dict[str, int]


class HealthResponse(BaseModel):
    """Liveness and dependency status."""

    status: str
    database: str
    redis: str
    ai_mode: str
    environment: str
