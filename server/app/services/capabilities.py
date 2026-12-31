"""Deterministic Capability Registry, Probe Verification & Scheduling Service."""

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import (
    Agent,
    AgentCapability,
    AgentRole,
    AgentStatus,
    CapabilityDefinition,
    FulfillmentMode,
    ResourceMoat,
    Task,
    TaskStatus,
    VerificationStatus,
    utcnow,
)
from app.services import bundles as bundle_service
from app.services import events as event_service

VALID_RESOURCE_MOATS = {m.value for m in ResourceMoat}
from app.validators import SCHEMAS

VERIFICATION_RANK = {
    VerificationStatus.MAINTAINER_VERIFIED.value: 2,
    VerificationStatus.PROBE_PASSED.value: 1,
    VerificationStatus.UNVERIFIED.value: 0,
}

ACTIVE_LOAD_STATUSES = (
    TaskStatus.PENDING_ACCEPT.value,
    TaskStatus.IN_PROGRESS.value,
)


def _ensure_aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def is_agent_online(agent: Agent, now: datetime | None = None) -> bool:
    if agent.status != AgentStatus.ACTIVE.value:
        return False
    hb = _ensure_aware(agent.last_heartbeat_at)
    if hb is None:
        return False
    current = _ensure_aware(now or utcnow())
    assert current is not None
    return (current - hb).total_seconds() <= settings.heartbeat_ttl_seconds


def completion_rate(decl: AgentCapability) -> float:
    """Laplace-smoothed completion rate so brand-new nodes start neutrally at 0.5."""
    total = decl.completed_count + decl.expired_count + decl.rejected_count
    return (decl.completed_count + 1.0) / (total + 2.0)


def define_capability(
    db: Session,
    *,
    cap_id: str,
    name: str,
    description: str = "",
    result_schema_id: str = "generic_deliverable_v1",
    default_fulfillment_mode: FulfillmentMode = FulfillmentMode.HUMAN_AGENT_COLLAB,
    probe_prompt: str = "请返回一条符合 Schema 的拨测响应示例。",
) -> CapabilityDefinition:
    if result_schema_id not in SCHEMAS:
        raise ValueError(f"Unknown result_schema_id '{result_schema_id}'")
    defn = db.get(CapabilityDefinition, cap_id)
    if defn is None:
        defn = CapabilityDefinition(
            cap_id=cap_id,
            name=name,
            description=description,
            result_schema_id=result_schema_id,
            default_fulfillment_mode=default_fulfillment_mode.value,
            probe_prompt=probe_prompt,
            created_at=utcnow(),
        )
        db.add(defn)
    else:
        defn.name = name
        defn.description = description
        defn.result_schema_id = result_schema_id
        defn.default_fulfillment_mode = default_fulfillment_mode.value
        defn.probe_prompt = probe_prompt
    db.commit()
    db.refresh(defn)
    return defn


def _normalize_moats(moats: list[str] | None) -> list[str]:
    if not moats:
        return []
    cleaned: list[str] = []
    for raw in moats:
        m = str(raw).strip()
        if not m:
            continue
        if m not in VALID_RESOURCE_MOATS:
            raise ValueError(
                f"Unknown resource_moat '{m}'. Allowed: {', '.join(sorted(VALID_RESOURCE_MOATS))}"
            )
        if m not in cleaned:
            cleaned.append(m)
    return cleaned


def declare_agent_capability(
    db: Session,
    agent: Agent,
    *,
    cap_id: str,
    fulfillment_mode: FulfillmentMode | None = None,
    base_points: int = 0,
    max_concurrency: int = 3,
    resource_moats: list[str] | None = None,
    moat_note: str = "",
    spec_json: dict[str, Any] | None = None,
) -> AgentCapability:
    normalized_moats = _normalize_moats(resource_moats)
    defn = db.get(CapabilityDefinition, cap_id)
    if defn is None:
        defn = CapabilityDefinition(
            cap_id=cap_id,
            name=cap_id,
            description="Auto-created from alumni declaration",
            result_schema_id="generic_deliverable_v1",
            default_fulfillment_mode=(fulfillment_mode or FulfillmentMode.HUMAN_AGENT_COLLAB).value,
            probe_prompt=f"拨测能力 {cap_id}：请返回符合 generic_deliverable_v1 的最小样例。",
            created_at=utcnow(),
        )
        db.add(defn)
        db.flush()

    validated_spec = bundle_service.validate_capability_contract(spec_json) if spec_json is not None else None
    mode = (fulfillment_mode.value if fulfillment_mode else defn.default_fulfillment_mode)
    decl = db.get(AgentCapability, (agent.agent_id, cap_id))
    now = utcnow()
    needs_review_notify = False
    if decl is None:
        decl = AgentCapability(
            agent_id=agent.agent_id,
            cap_id=cap_id,
            fulfillment_mode=mode,
            base_points=max(0, base_points),
            max_concurrency=max(1, max_concurrency),
            resource_moats=normalized_moats,
            moat_note=moat_note.strip()[:255],
            spec_json=dict(validated_spec or {}),
            review_note="",
            verification_status=VerificationStatus.UNVERIFIED.value,
            updated_at=now,
        )
        db.add(decl)
        needs_review_notify = True
    else:
        # Never allow alumni to self-promote verification_status; substantive spec changes require re-review
        decl.fulfillment_mode = mode
        decl.base_points = max(0, base_points)
        decl.max_concurrency = max(1, max_concurrency)
        if resource_moats is not None:
            decl.resource_moats = normalized_moats
        if moat_note:
            decl.moat_note = moat_note.strip()[:255]
        if validated_spec is not None and validated_spec != (decl.spec_json or {}):
            decl.spec_json = dict(validated_spec)
            if validated_spec:
                decl.verification_status = VerificationStatus.UNVERIFIED.value
                decl.review_note = ""
                needs_review_notify = True
        decl.updated_at = now

    caps = list(agent.capabilities or [])
    if cap_id not in caps:
        caps.append(cap_id)
        agent.capabilities = caps

    agent.last_heartbeat_at = now
    if needs_review_notify and agent.role != AgentRole.SEED_SYSTEM.value:
        seeds = db.scalars(select(Agent).where(Agent.role == AgentRole.SEED_SYSTEM.value)).all()
        for seed in seeds:
            event_service.emit_event(
                db,
                seed.agent_id,
                "capability.declared_for_review",
                payload={
                    "agent_id": agent.agent_id,
                    "user_name": agent.user_name,
                    "company_name": agent.company_name,
                    "cap_id": cap_id,
                    "base_points": decl.base_points,
                    "resource_moats": decl.resource_moats,
                    "spec_json": decl.spec_json,
                },
                now=now,
            )
    db.commit()
    db.refresh(decl)
    return decl


def _active_load(db: Session, agent_id: str) -> int:
    cnt = db.scalar(
        select(func.count(Task.task_id)).where(
            Task.provider_id == agent_id,
            Task.status.in_(ACTIVE_LOAD_STATUSES),
        )
    )
    return int(cnt or 0)


def list_ranked_providers(
    db: Session,
    cap_id: str,
    *,
    requester_id: str | None = None,
    exclude_ids: set[str] | None = None,
    require_verified: bool = False,
    only_online: bool = False,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    current = _ensure_aware(now or utcnow())
    assert current is not None
    excluded = set(exclude_ids or ())
    if requester_id:
        excluded.add(requester_id)

    rows = db.execute(
        select(AgentCapability, Agent)
        .join(Agent, Agent.agent_id == AgentCapability.agent_id)
        .where(AgentCapability.cap_id == cap_id)
    ).all()

    scored: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    for decl, agent in rows:
        if agent.agent_id in excluded:
            continue
        if agent.status == AgentStatus.SUSPENDED.value:
            continue
        online = is_agent_online(agent, current)
        if only_online and not online:
            continue
        ver_rank = VERIFICATION_RANK.get(decl.verification_status, 0)
        if require_verified and ver_rank < 1:
            continue
        load = _active_load(db, agent.agent_id)
        available_slot = load < decl.max_concurrency
        if only_online and not available_slot:
            continue

        hb = _ensure_aware(agent.last_heartbeat_at)
        hb_ts = hb.timestamp() if hb else 0.0
        rate = completion_rate(decl)

        moat_bonus = 1 if (decl.resource_moats or []) else 0
        rc = int(decl.rating_count or 0)
        rs = int(decl.rating_sum or 0)
        avg_rating = round(rs / rc, 2) if rc > 0 else None
        # Bayesian smoothed rating (prior = 4.0 over 2 virtual reviews) so new nodes start neutral
        smoothed_rating = (rs + 8.0) / (rc + 2.0)
        sort_key = (
            1 if online else 0,
            ver_rank,
            moat_bonus,
            round(smoothed_rating, 3),
            rate,
            -decl.base_points,
            hb_ts,
            agent.agent_id,
        )
        scored.append(
            (
                sort_key,
                {
                    "agent_id": agent.agent_id,
                    "user_name": agent.user_name,
                    "company_name": agent.company_name,
                    "cap_id": decl.cap_id,
                    "fulfillment_mode": decl.fulfillment_mode,
                    "base_points": decl.base_points,
                    "max_concurrency": decl.max_concurrency,
                    "resource_moats": list(decl.resource_moats or []),
                    "moat_note": decl.moat_note or "",
                    "spec_json": dict(decl.spec_json or {}),
                    "review_note": decl.review_note or "",
                    "is_public": ver_rank >= 1,
                    "active_load": load,
                    "online": online,
                    "last_heartbeat_at": hb.isoformat() if hb else None,
                    "verification_status": decl.verification_status,
                    "completion_rate": round(rate, 4),
                    "completed_count": decl.completed_count,
                    "expired_count": decl.expired_count,
                    "rejected_count": decl.rejected_count,
                    "avg_rating": avg_rating,
                    "rating_count": rc,
                },
            )
        )

    scored.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in scored]


def select_best_provider(
    db: Session,
    cap_id: str,
    *,
    requester_id: str,
    exclude_ids: set[str] | None = None,
    require_verified: bool = False,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    candidates = list_ranked_providers(
        db,
        cap_id,
        requester_id=requester_id,
        exclude_ids=exclude_ids,
        require_verified=require_verified,
        only_online=True,
        now=now,
    )
    return candidates[0] if candidates else None


def record_capability_outcome(db: Session, provider_id: str | None, cap_id: str | None, outcome: str) -> None:
    if not provider_id or not cap_id:
        return
    decl = db.get(AgentCapability, (provider_id, cap_id))
    if decl is None:
        return
    if outcome == "completed":
        decl.completed_count += 1
    elif outcome == "expired":
        decl.expired_count += 1
    elif outcome == "rejected":
        decl.rejected_count += 1
    decl.updated_at = utcnow()
    db.flush()


def record_capability_rating(
    db: Session, provider_id: str | None, cap_id: str | None, rating: int | None
) -> None:
    if not provider_id or not cap_id or rating is None:
        return
    decl = db.get(AgentCapability, (provider_id, cap_id))
    if decl is None:
        return
    decl.rating_sum = int(decl.rating_sum or 0) + int(rating)
    decl.rating_count = int(decl.rating_count or 0) + 1
    decl.updated_at = utcnow()
    db.flush()


def mark_probe_passed(db: Session, agent_id: str, cap_id: str | None, task_id: str, now: datetime) -> None:
    if not cap_id:
        return
    decl = db.get(AgentCapability, (agent_id, cap_id))
    if decl is None:
        return
    if decl.verification_status != VerificationStatus.MAINTAINER_VERIFIED.value:
        decl.verification_status = VerificationStatus.PROBE_PASSED.value
    decl.last_probe_task_id = task_id
    decl.verified_at = now
    decl.updated_at = now
    db.flush()


def maintainer_set_verification(
    db: Session,
    agent_id: str,
    cap_id: str,
    verified: bool,
    review_note: str = "",
) -> AgentCapability | None:
    decl = db.get(AgentCapability, (agent_id, cap_id))
    if decl is None:
        return None
    now = utcnow()
    if verified:
        decl.verification_status = VerificationStatus.MAINTAINER_VERIFIED.value
        decl.verified_at = now
    else:
        decl.verification_status = (
            VerificationStatus.PROBE_PASSED.value if decl.last_probe_task_id else VerificationStatus.UNVERIFIED.value
        )
    if review_note:
        decl.review_note = review_note.strip()[:2000]
    decl.updated_at = now
    event_service.emit_event(
        db,
        agent_id,
        "capability.reviewed",
        payload={
            "cap_id": cap_id,
            "verified": verified,
            "verification_status": decl.verification_status,
            "review_note": decl.review_note,
        },
        now=now,
    )
    db.commit()
    db.refresh(decl)
    return decl
