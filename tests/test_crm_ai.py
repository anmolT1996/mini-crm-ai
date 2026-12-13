from collections.abc import Generator
from pathlib import Path

import fakeredis
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app import database, worker
from app.config import Settings, get_settings
from app.database import Base, get_db
from app.main import app
from app.redis_client import get_redis


@pytest.fixture()
def crm_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[dict, None, None]:
    db_file = tmp_path / "test_crm.db"
    db_url = f"sqlite:///{db_file}"

    test_engine = create_engine(db_url, connect_args={"check_same_thread": False})
    TestingSessionLocal = sessionmaker(
        bind=test_engine,
        autocommit=False,
        autoflush=False,
        class_=Session,
    )
    Base.metadata.create_all(bind=test_engine)
    fake_redis = fakeredis.FakeRedis(decode_responses=True)

    test_settings = Settings(
        _env_file=None,
        database_url=db_url,
        redis_url="memory://",
        celery_broker_url="memory://",
        celery_result_backend="cache+memory://",
        celery_task_always_eager=True,
        api_key="test-crm-key",
    )

    def override_get_db() -> Generator[Session, None, None]:
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_redis] = lambda: fake_redis
    app.dependency_overrides[get_settings] = lambda: test_settings

    monkeypatch.setattr(database, "engine", test_engine)
    monkeypatch.setattr(database, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(worker, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(worker, "get_redis", lambda: fake_redis)
    monkeypatch.setattr(worker, "settings", test_settings)

    worker.celery_app.conf.task_always_eager = True
    worker.celery_app.conf.broker_url = "memory://"
    worker.celery_app.conf.result_backend = "cache+memory://"

    with TestClient(app) as client:
        yield {
            "client": client,
            "redis": fake_redis,
            "headers": {"X-API-Key": "test-crm-key"},
        }

    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=test_engine)
    test_engine.dispose()


def test_health_check(crm_env: dict) -> None:
    res = crm_env["client"].get("/health")
    assert res.status_code == 200
    assert res.json() == {
        "status": "healthy",
        "database": "ok",
        "redis": "ok",
        "ai_mode": "deterministic_agent",
        "environment": "development",
    }


def test_high_intent_lead_triage_and_agent_trace(crm_env: dict) -> None:
    client: TestClient = crm_env["client"]
    headers = crm_env["headers"]

    res = client.post(
        "/api/v1/leads/triage",
        headers=headers,
        json={
            "source": "inbound_email",
            "raw_inquiry": (
                "Hi, I'm Priya Nair from Zenith Logistics (priya@zenithlogistics.in, +91-9820112233). "
                "We need a custom FastAPI + PostgreSQL CRM with AI follow-ups. "
                "Budget is around $4,500 and we want to launch within 3 weeks."
            ),
        },
    )
    assert res.status_code == 202
    lead_id = res.json()["id"]

    detail = client.get(f"/api/v1/leads/{lead_id}", headers=headers)
    assert detail.status_code == 200
    body = detail.json()
    assert body["processing_status"] == "completed"
    assert body["company"] == "Zenith Logistics"
    assert body["email"] == "priya@zenithlogistics.in"
    assert body["budget_usd"] == 4500
    assert body["score"] >= 75
    assert body["stage"] == "qualified"
    assert body["intent"] == "high_intent_buyer"
    assert len(body["agent_trace"]) == 3
    assert [s["agent"] for s in body["agent_trace"]] == [
        "EntityExtractionAgent",
        "QualificationScoringAgent",
        "OutreachDraftAgent",
    ]
    assert "Priya" in body["suggested_reply"]
    assert len(body["activities"]) == 2


def test_spam_filtering_and_missing_info_detection(crm_env: dict) -> None:
    client: TestClient = crm_env["client"]
    headers = crm_env["headers"]

    spam_res = client.post(
        "/api/v1/leads/triage",
        headers=headers,
        json={"raw_inquiry": "Claim our crypto giveaway and buy followers with SEO backlinks today!"},
    )
    assert spam_res.status_code == 202
    spam_detail = client.get(f"/api/v1/leads/{spam_res.json()['id']}", headers=headers).json()
    assert spam_detail["stage"] == "disqualified"
    assert spam_detail["intent"] == "spam_or_low_fit"

    vague_res = client.post(
        "/api/v1/leads/triage",
        headers=headers,
        json={"raw_inquiry": "Hello, we need an AI chatbot and web scraper built for our team."},
    )
    vague_detail = client.get(f"/api/v1/leads/{vague_res.json()['id']}", headers=headers).json()
    assert vague_detail["stage"] in {"nurture", "discovery"}
    assert "Target budget range" in vague_detail["missing_info"]


def test_stage_transition_and_redis_pipeline_cache(crm_env: dict) -> None:
    client: TestClient = crm_env["client"]
    headers = crm_env["headers"]

    create_res = client.post(
        "/api/v1/leads/triage",
        headers=headers,
        json={
            "raw_inquiry": "I'm Alex from Nova Retail (alex@novaretail.com). Budget is $2,500 within 2 weeks for a FastAPI CRM."
        },
    )
    lead_id = create_res.json()["id"]

    # First summary call -> MISS, second -> HIT
    sum1 = client.get("/api/v1/pipeline/summary", headers=headers)
    assert sum1.status_code == 200
    assert sum1.headers["X-Cache"] == "MISS"
    assert sum1.json()["total_leads"] == 1
    assert sum1.json()["total_pipeline_usd"] == 2500

    sum2 = client.get("/api/v1/pipeline/summary", headers=headers)
    assert sum2.headers["X-Cache"] == "HIT"

    # Stage update invalidates cache -> next summary call is MISS
    patch_res = client.patch(
        f"/api/v1/leads/{lead_id}/stage",
        headers=headers,
        json={"stage": "proposal_sent", "note": "Sent architecture proposal."},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["stage"] == "proposal_sent"
    assert any(a["event_type"] == "stage_updated" for a in patch_res.json()["activities"])

    sum3 = client.get("/api/v1/pipeline/summary", headers=headers)
    assert sum3.headers["X-Cache"] == "MISS"
    assert sum3.json()["counts_by_stage"]["proposal_sent"] == 1
