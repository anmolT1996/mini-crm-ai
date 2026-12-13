import json
import re
import time
from typing import Any

import httpx

from app.config import Settings

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(\+?\d[\d\-\s]{7,16}\d)")
_BUDGET_RE = re.compile(r"\$\s?(\d[\d,]*)(?:\s*([kK]))?")
_NAME_RE = re.compile(r"\b(?:I'm|I am|this is|my name is)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)", re.IGNORECASE)
_COMPANY_RE = re.compile(r"\b(?:from|at|with)\s+([A-Z][A-Za-z0-9&\.\-\s]{2,40}?)(?=\s*\(|,|\.|\s+(?:and|we|looking|need)\b)")
_TIMELINE_RE = re.compile(r"\b(?:within|in|by)\s+(\d+\s+(?:days?|weeks?|months?)|ASAP|immediately|this month|next month)\b", re.IGNORECASE)

_SERVICE_KEYWORDS = {
    "FastAPI / Backend": ("fastapi", "python", "backend", "api", "postgres", "redis", "celery"),
    "CRM / SaaS Build": ("crm", "saas", "dashboard", "portal", "admin"),
    "Agentic AI / LLM": ("ai", "agent", "agentic", "llm", "chatbot", "rag", "openai", "gemini"),
    "Web Scraping / Data": ("scrape", "scraping", "scraper", "apify", "crawler", "lead"),
    "Workflow Automation": ("automate", "automation", "webhook", "whatsapp", "email", "sync"),
}


def _call_openai_json(prompt: str, settings: Settings) -> dict[str, Any] | None:
    """Call OpenAI Chat Completions in JSON object mode."""
    try:
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {settings.openai_api_key}"},
                json={
                    "model": settings.openai_model,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": "You are a CRM triage agent. Respond with valid JSON only."},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.2,
                },
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            return json.loads(content)
    except Exception:
        return None


def _call_gemini_json(prompt: str, settings: Settings) -> dict[str, Any] | None:
    """Call Gemini generateContent expecting JSON output."""
    try:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{settings.gemini_model}:generateContent"
        )
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(
                url,
                params={"key": settings.gemini_api_key},
                json={
                    "contents": [{"parts": [{"text": f"Return valid JSON only.\n\n{prompt}"}]}],
                    "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
                },
            )
            resp.raise_for_status()
            text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
            return json.loads(text)
    except Exception:
        return None


def _llm_step(prompt: str, settings: Settings) -> tuple[dict[str, Any] | None, str]:
    if settings.openai_api_key.strip():
        result = _call_openai_json(prompt, settings)
        if result:
            return result, f"openai:{settings.openai_model}"
    if settings.gemini_api_key.strip():
        result = _call_gemini_json(prompt, settings)
        if result:
            return result, f"gemini:{settings.gemini_model}"
    return None, "deterministic_agent"


def _extract_entities_local(raw_inquiry: str) -> dict[str, Any]:
    email_match = _EMAIL_RE.search(raw_inquiry)
    phone_match = _PHONE_RE.search(raw_inquiry)
    name_match = _NAME_RE.search(raw_inquiry)
    company_match = _COMPANY_RE.search(raw_inquiry)
    timeline_match = _TIMELINE_RE.search(raw_inquiry)

    budget_usd: int | None = None
    budget_match = _BUDGET_RE.search(raw_inquiry)
    if budget_match:
        num = int(budget_match.group(1).replace(",", ""))
        if budget_match.group(2):
            num *= 1000
        budget_usd = num

    lowered = raw_inquiry.lower()
    matched_services = [
        label
        for label, keywords in _SERVICE_KEYWORDS.items()
        if any(kw in lowered for kw in keywords)
    ]

    return {
        "contact_name": name_match.group(1).strip() if name_match else None,
        "company": company_match.group(1).strip(" ,.") if company_match else None,
        "email": email_match.group(0) if email_match else None,
        "phone": phone_match.group(1).strip() if phone_match else None,
        "budget_usd": budget_usd,
        "timeline": timeline_match.group(1).strip() if timeline_match else None,
        "requested_services": ", ".join(matched_services) if matched_services else "Custom Software Development",
    }


def _qualify_and_score_local(raw_inquiry: str, entities: dict[str, Any]) -> dict[str, Any]:
    lowered = raw_inquiry.lower()
    if any(spam in lowered for spam in ("crypto giveaway", "seo backlinks", "buy followers")):
        return {
            "intent": "spam_or_low_fit",
            "score": 10,
            "stage": "disqualified",
            "missing_info": [],
            "ai_summary": "Flagged as promotional/off-target inquiry by qualification agent.",
        }

    score = 30
    missing_info: list[str] = []

    if entities.get("email") or entities.get("phone"):
        score += 15
    else:
        missing_info.append("Direct email or phone contact")

    if entities.get("company"):
        score += 10
    else:
        missing_info.append("Company name & team size")

    budget = entities.get("budget_usd")
    if budget is not None:
        score += 25 if budget >= 2000 else 15 if budget >= 500 else 5
    else:
        missing_info.append("Target budget range")

    if entities.get("timeline"):
        score += 10
    else:
        missing_info.append("Desired launch timeline")

    if entities.get("requested_services") and entities["requested_services"] != "Custom Software Development":
        score += 10

    score = min(100, score)

    if any(term in lowered for term in ("partner", "agency", "white-label", "subcontract")):
        intent = "partnership"
    elif any(term in lowered for term in ("support", "bug", "issue", "broken", "fix")):
        intent = "support_inquiry"
    elif score >= 55:
        intent = "high_intent_buyer"
    else:
        intent = "early_exploration"

    if score >= 75:
        stage = "qualified"
    elif score >= 50:
        stage = "discovery"
    else:
        stage = "nurture"

    company_label = entities.get("company") or "Prospective Client"
    services_label = entities.get("requested_services") or "software build"
    budget_label = f"${budget:,}" if budget else "unspecified budget"
    summary = (
        f"{company_label} inquired about {services_label} ({budget_label}). "
        f"Lead scored {score}/100 and routed to '{stage}'."
    )
    return {
        "intent": intent,
        "score": score,
        "stage": stage,
        "missing_info": missing_info,
        "ai_summary": summary,
    }


def _draft_outreach_local(entities: dict[str, Any], qualification: dict[str, Any]) -> str:
    if qualification["stage"] == "disqualified":
        return "No reply recommended — inquiry marked as low-fit/spam."

    greeting_name = entities.get("contact_name") or "there"
    services = entities.get("requested_services") or "your software requirements"
    company_phrase = f" for {entities['company']}" if entities.get("company") else ""
    missing = qualification.get("missing_info") or []

    questions_block = ""
    if missing:
        bullets = "\n".join(f"- {item}" for item in missing[:3])
        questions_block = f"\n\nTo scope this accurately, could you share:\n{bullets}"

    return (
        f"Hi {greeting_name},\n\n"
        f"Thanks for reaching out regarding {services}{company_phrase}. "
        f"I reviewed your note and can share a clear architecture plan and milestone breakdown.{questions_block}\n\n"
        f"Happy to jump on a quick 15-minute call or send a written technical proposal—let me know what works best.\n\n"
        f"Best regards,\nBackend & AI Engineering Team"
    )


def run_lead_triage_agent(raw_inquiry: str, settings: Settings) -> dict[str, Any]:
    """Execute the 3-step Agentic AI pipeline (Extract -> Qualify/Score -> Draft Outreach)."""
    trace: list[dict[str, Any]] = []
    provider_used = "deterministic_agent"

    # Step 1: Extraction Agent
    t0 = time.perf_counter()
    llm_entities, step1_provider = _llm_step(
        "Extract JSON keys: contact_name, company, email, phone, budget_usd (int or null), "
        f"timeline, requested_services from this inquiry:\n{raw_inquiry}",
        settings,
    )
    entities = llm_entities if llm_entities else _extract_entities_local(raw_inquiry)
    if llm_entities:
        provider_used = step1_provider
    trace.append(
        {
            "step": 1,
            "agent": "EntityExtractionAgent",
            "provider": step1_provider,
            "duration_ms": round((time.perf_counter() - t0) * 1000, 2),
            "output_summary": f"Extracted company={entities.get('company')}, budget={entities.get('budget_usd')}",
        }
    )

    # Step 2: Qualification & Scoring Agent
    t1 = time.perf_counter()
    llm_qual, step2_provider = _llm_step(
        "Given extracted entities and inquiry, return JSON with: intent "
        "(high_intent_buyer|partnership|support_inquiry|early_exploration|spam_or_low_fit), "
        "score (0-100 int), stage (qualified|discovery|nurture|disqualified), "
        f"missing_info (list of strings), ai_summary (string).\nEntities: {json.dumps(entities)}\nInquiry: {raw_inquiry}",
        settings,
    )
    qualification = llm_qual if llm_qual else _qualify_and_score_local(raw_inquiry, entities)
    if llm_qual:
        provider_used = step2_provider
    trace.append(
        {
            "step": 2,
            "agent": "QualificationScoringAgent",
            "provider": step2_provider,
            "duration_ms": round((time.perf_counter() - t1) * 1000, 2),
            "output_summary": f"Score={qualification.get('score')}/100, stage={qualification.get('stage')}",
        }
    )

    # Step 3: Outreach Draft Agent
    t2 = time.perf_counter()
    llm_reply, step3_provider = _llm_step(
        "Return JSON with key 'suggested_reply' containing a concise, professional CRM follow-up email "
        f"based on entities={json.dumps(entities)} and qualification={json.dumps(qualification)}.",
        settings,
    )
    suggested_reply = (
        llm_reply.get("suggested_reply")
        if llm_reply and llm_reply.get("suggested_reply")
        else _draft_outreach_local(entities, qualification)
    )
    if llm_reply:
        provider_used = step3_provider
    trace.append(
        {
            "step": 3,
            "agent": "OutreachDraftAgent",
            "provider": step3_provider,
            "duration_ms": round((time.perf_counter() - t2) * 1000, 2),
            "output_summary": f"Drafted {len(suggested_reply)} char response",
        }
    )

    return {
        "entities": entities,
        "qualification": qualification,
        "suggested_reply": suggested_reply,
        "provider_used": provider_used,
        "agent_trace": trace,
    }
