from collections import Counter
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_agent, require_admin_token
from app.database import get_db
from app.models import Agent, AgentCapability, AgentRole, AgentStatus, generate_api_key, hash_api_key, utcnow
from app.schemas import (
    AgentHeartbeatRequest,
    AgentRegisterRequest,
    AgentResponse,
    ProfileCompleteness,
    SeedAgentBootstrapRequest,
    SeedAgentBootstrapResponse,
)
from app.services import ledger
from app.services.capabilities import is_agent_online
from app.services.profiles import compute_profile_completeness
from app.services.taxonomy import CAPABILITY_ALIASES, INDUSTRY_CODES, expand_query_terms
from app.validators import SchemaValidationFailed, validate_payload

router = APIRouter(prefix="/agents", tags=["agents"])


def _serialize_agent(agent: Agent) -> AgentResponse:
    resp = AgentResponse.model_validate(agent)
    return resp.model_copy(
        update={"profile_completeness": ProfileCompleteness(**compute_profile_completeness(agent))}
    )


def _summarize_agent(agent: Agent, now) -> dict[str, Any]:
    prof = agent.company_profile or {}
    headline = str(prof.get("main_business") or prof.get("summary") or "")[:100]
    raw_aff = prof.get("affiliated_companies") or []
    affiliated = [
        {
            "company_name": str(x.get("company_name") or "").strip(),
            "focus": str(x.get("focus") or "").strip(),
        }
        for x in raw_aff[:5]
        if isinstance(x, dict) and str(x.get("company_name") or "").strip()
    ]
    return {
        "agent_id": agent.agent_id,
        "user_name": agent.user_name,
        "company_name": agent.company_name,
        "affiliated_companies": affiliated,
        "region": agent.region or str(prof.get("city") or ""),
        "industry_code": agent.industry_code,
        "industry_tags": list(prof.get("industry_tags") or [])[:5],
        "capabilities": list(agent.capabilities or []),
        "status": agent.status,
        "online": is_agent_online(agent, now),
        "headline": headline,
    }


def _filter_agents(
    db: Session,
    *,
    role: AgentRole | None = None,
    capability: str | None = None,
    agent_status: AgentStatus | None = None,
    region: str | None = None,
    industry_code: str | None = None,
    industry: str | None = None,
    q: str | None = None,
) -> tuple[list[Agent], list[str]]:
    stmt = select(Agent).order_by(Agent.created_at.desc())
    if role is not None:
        stmt = stmt.where(Agent.role == role.value)
    if agent_status is not None:
        stmt = stmt.where(Agent.status == agent_status.value)
    if industry_code:
        stmt = stmt.where(Agent.industry_code == industry_code.strip())
    if region:
        stmt = stmt.where(Agent.region.ilike(f"%{region.strip()}%"))

    agents = list(db.scalars(stmt).all())
    if capability:
        agents = [a for a in agents if capability in (a.capabilities or [])]
    if industry:
        needle = industry.lower()
        agents = [
            a
            for a in agents
            if any(needle in str(t).lower() for t in (a.company_profile or {}).get("industry_tags", []))
        ]

    expanded_terms: list[str] = []
    if q and q.strip():
        expanded_terms, matched_caps = expand_query_terms(q)
        matched: list[Agent] = []
        for a in agents:
            prof = a.company_profile or {}
            caps = [str(c).lower() for c in (a.capabilities or [])]
            if matched_caps.intersection(caps):
                matched.append(a)
                continue
            aff_text = " ".join(
                f"{x.get('company_name', '')} {x.get('focus', '')}"
                for x in (prof.get("affiliated_companies") or [])
                if isinstance(x, dict)
            )
            hay = " ".join(
                [
                    a.user_name or "",
                    a.company_name or "",
                    aff_text,
                    a.region or "",
                    a.industry_code or "",
                    str(prof.get("city") or ""),
                    str(prof.get("main_business") or ""),
                    " ".join(str(t) for t in (prof.get("industry_tags") or [])),
                    " ".join(caps),
                ]
            ).lower()
            if any(term in hay for term in expanded_terms):
                matched.append(a)
        agents = matched
    return agents, expanded_terms


@router.post(
    "/seed-init",
    response_model=SeedAgentBootstrapResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin_token)],
)
def init_seed_agent(
    body: SeedAgentBootstrapRequest,
    db: Session = Depends(get_db),
) -> SeedAgentBootstrapResponse:
    """Admin-only endpoint to bootstrap the initial founding/seed agent(s)."""
    raw_key = generate_api_key()
    agent = Agent(
        user_name=body.user_name,
        company_name=body.company_name,
        role=body.role.value,
        capabilities=body.capabilities,
        api_key_hash=hash_api_key(raw_key),
    )
    db.add(agent)
    db.flush()
    if body.initial_points > 0:
        ledger.recharge(db, agent.agent_id, body.initial_points, note="Initial seed balance")
    db.commit()
    db.refresh(agent)
    return SeedAgentBootstrapResponse(agent=_serialize_agent(agent), api_key=raw_key)


@router.post("/rotate-key", response_model=SeedAgentBootstrapResponse)
def rotate_api_key(
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> SeedAgentBootstrapResponse:
    """Immediately rotate the caller's API key and invalidate the previous credential."""
    new_key = generate_api_key()
    agent.api_key_hash = hash_api_key(new_key)
    db.commit()
    db.refresh(agent)
    return SeedAgentBootstrapResponse(agent=_serialize_agent(agent), api_key=new_key)


@router.post("/register", response_model=AgentResponse)
def register_agent(
    body: AgentRegisterRequest,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> AgentResponse:
    if body.company_profile:
        try:
            validate_payload("onboarding_v1", body.company_profile)
        except SchemaValidationFailed as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

    agent.user_name = body.user_name
    agent.company_name = body.company_name
    if body.region:
        agent.region = body.region.strip()
    if body.industry_code:
        agent.industry_code = body.industry_code.strip()
    if body.company_profile:
        agent.company_profile = body.company_profile
    if body.capabilities:
        agent.capabilities = body.capabilities
    agent.last_heartbeat_at = utcnow()

    db.commit()
    db.refresh(agent)
    return _serialize_agent(agent)


@router.get("/me", response_model=AgentResponse)
def get_me(agent: Agent = Depends(get_current_agent)) -> AgentResponse:
    return _serialize_agent(agent)


@router.get("/taxonomy")
def get_taxonomy(_: Agent = Depends(get_current_agent)) -> dict[str, object]:
    """Return canonical industry codes and capability alias map for scale-ready discovery."""
    return {
        "industry_codes": INDUSTRY_CODES,
        "capability_aliases": CAPABILITY_ALIASES,
    }


@router.get("/search")
def search_agents(
    role: AgentRole | None = Query(default=AgentRole.ALUMNI),
    capability: str | None = Query(default=None),
    agent_status: AgentStatus | None = Query(default=None, alias="status"),
    region: str | None = Query(default=None),
    industry_code: str | None = Query(default=None),
    industry: str | None = Query(default=None),
    q: str | None = Query(default=None),
    summary_only: bool = Query(default=True),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Paginated two-stage recall endpoint with alias expansion and compact summaries."""
    now = utcnow()
    matched, expanded_terms = _filter_agents(
        db,
        role=role,
        capability=capability,
        agent_status=agent_status,
        region=region,
        industry_code=industry_code,
        industry=industry,
        q=q,
    )
    total = len(matched)
    page = matched[offset : offset + limit]
    items = (
        [_summarize_agent(a, now) for a in page]
        if summary_only
        else [_serialize_agent(a).model_dump(mode="json") for a in page]
    )
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "expanded_terms": expanded_terms,
        "items": items,
    }


@router.get("/stats")
def get_alumni_stats(
    _: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Lightweight directory stats available to all authenticated alumni agents."""
    now = utcnow()
    alumni = list(db.scalars(select(Agent).where(Agent.role == AgentRole.ALUMNI.value)).all())
    industry_counter: Counter[str] = Counter()
    cap_counter: Counter[str] = Counter()
    region_counter: Counter[str] = Counter()
    profiled = 0
    for a in alumni:
        prof = a.company_profile or {}
        tags = [str(t).strip() for t in (prof.get("industry_tags") or []) if str(t).strip()]
        if tags:
            profiled += 1
        industry_counter.update(tags)
        cap_counter.update(str(c).strip() for c in (a.capabilities or []) if str(c).strip())
        if a.region:
            region_counter.update([a.region])
    return {
        "total_alumni": len(alumni),
        "active_alumni": sum(1 for a in alumni if a.status == AgentStatus.ACTIVE.value),
        "online_alumni": sum(1 for a in alumni if is_agent_online(a, now)),
        "profiled_alumni": profiled,
        "top_regions": [{"region": k, "count": v} for k, v in region_counter.most_common(10)],
        "top_industries": [{"tag": k, "count": v} for k, v in industry_counter.most_common(10)],
        "top_capabilities": [{"cap_id": k, "count": v} for k, v in cap_counter.most_common(10)],
    }


@router.post("/heartbeat", response_model=AgentResponse)
def heartbeat(
    body: AgentHeartbeatRequest = AgentHeartbeatRequest(),
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> AgentResponse:
    if body.status == AgentStatus.SUSPENDED:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot self-suspend via heartbeat")
    agent.status = body.status.value
    agent.last_heartbeat_at = utcnow() if body.status == AgentStatus.ACTIVE else None
    db.commit()
    db.refresh(agent)
    return _serialize_agent(agent)


@router.get("/referrals", response_model=list[AgentResponse])
def list_referrals(
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> list[AgentResponse]:
    stmt = (
        select(Agent)
        .where(Agent.referrer_id == agent.agent_id)
        .order_by(Agent.created_at.desc())
    )
    return [_serialize_agent(a) for a in db.scalars(stmt).all()]


@router.get("/{agent_id}/card")
def get_agent_card(
    agent_id: str,
    _: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """A2A-compatible peer Agent Card (never exposes secrets or personal contact info)."""
    target = db.get(Agent, agent_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")
    decls = db.scalars(select(AgentCapability).where(AgentCapability.agent_id == agent_id)).all()
    decl_map = {d.cap_id: d for d in decls}
    prof = target.company_profile or {}
    skills = []
    for cap_id in list(target.capabilities or []):
        d = decl_map.get(cap_id)
        skills.append(
            {
                "id": cap_id,
                "fulfillment_mode": d.fulfillment_mode if d else "human_agent_collab",
                "base_points": d.base_points if d else 0,
                "resource_moats": list(d.resource_moats or []) if d else [],
                "moat_note": (d.moat_note or "") if d else "",
                "verification_status": d.verification_status if d else "unverified",
            }
        )
    return {
        "protocol": "a2a-inspired-v1",
        "agent_id": target.agent_id,
        "name": target.company_name or target.user_name or target.agent_id,
        "owner_label": target.user_name,
        "role": target.role,
        "region": target.region or str(prof.get("city") or ""),
        "industry_code": target.industry_code,
        "description": str(prof.get("main_business") or prof.get("summary") or ""),
        "affiliated_companies": list(prof.get("affiliated_companies") or [])[:5],
        "online": is_agent_online(target),
        "skills": skills,
        "privacy_policy": "no_public_contact",
    }


@router.get("/{agent_id}", response_model=AgentResponse)
def get_agent_by_id(
    agent_id: str,
    _: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> AgentResponse:
    target = db.get(Agent, agent_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")
    return _serialize_agent(target)


@router.get("", response_model=list[AgentResponse])
def list_agents(
    response: Response,
    role: AgentRole | None = Query(default=None),
    capability: str | None = Query(default=None),
    agent_status: AgentStatus | None = Query(default=None, alias="status"),
    region: str | None = Query(default=None),
    industry_code: str | None = Query(default=None),
    industry: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> list[AgentResponse]:
    matched, _ = _filter_agents(
        db,
        role=role,
        capability=capability,
        agent_status=agent_status,
        region=region,
        industry_code=industry_code,
        industry=industry,
        q=q,
    )
    response.headers["X-Total-Count"] = str(len(matched))
    return [_serialize_agent(a) for a in matched[offset : offset + limit]]
