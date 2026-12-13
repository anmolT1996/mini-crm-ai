import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DealLead(Base):
    """CRM lead/deal record enriched by the multi-step Agentic AI pipeline."""

    __tablename__ = "deal_leads"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    source: Mapped[str] = mapped_column(String(64), default="web_form", nullable=False)
    raw_inquiry: Mapped[str] = mapped_column(Text, nullable=False)

    contact_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    company: Mapped[str | None] = mapped_column(String(200), nullable=True)
    email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    budget_usd: Mapped[int | None] = mapped_column(Integer, nullable=True)
    timeline: Mapped[str | None] = mapped_column(String(120), nullable=True)
    requested_services: Mapped[str | None] = mapped_column(String(300), nullable=True)

    intent: Mapped[str] = mapped_column(String(64), default="pending", nullable=False, index=True)
    score: Mapped[int] = mapped_column(Integer, default=0, nullable=False, index=True)
    stage: Mapped[str] = mapped_column(String(40), default="new", nullable=False, index=True)
    processing_status: Mapped[str] = mapped_column(String(32), default="queued", nullable=False)
    ai_provider: Mapped[str] = mapped_column(String(40), default="pending", nullable=False)
    ai_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    suggested_reply: Mapped[str | None] = mapped_column(Text, nullable=True)
    missing_info_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    agent_trace_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)

    celery_task_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        onupdate=_utcnow,
        nullable=False,
    )

    activities: Mapped[list["ActivityLog"]] = relationship(
        back_populates="lead",
        cascade="all, delete-orphan",
        order_by="ActivityLog.created_at.desc()",
    )


class ActivityLog(Base):
    """Chronological CRM audit log per lead (agent runs, stage transitions, notes)."""

    __tablename__ = "activity_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("deal_leads.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    actor: Mapped[str] = mapped_column(String(80), nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    lead: Mapped["DealLead"] = relationship(back_populates="activities")
