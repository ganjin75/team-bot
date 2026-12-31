from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import require_admin_token
from app.database import get_db
from app.models import (
    Agent,
    AgentCapability,
    AgentStatus,
    CapabilityDefinition,
    FeedbackItem,
    LedgerEntryType,
    PointLedger,
    Task,
    TaskStatus,
    VerificationStatus,
    utcnow,
)
from app.schemas import (
    AgentCapabilityResponse,
    AgentResponse,
    CapabilityVerifyRequest,
    FeedbackResponse,
    FeedbackUpdateRequest,
    PointLedgerResponse,
)
from app.services import capabilities as cap_service
from app.services import events as event_service
from app.services.capabilities import is_agent_online
from app.services.ledger import ACTIVE_ESCROW_STATUSES

router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin_token)],
)


class AdminAgentStatusRequest(BaseModel):
    status: AgentStatus


@router.get("/overview")
def admin_overview(db: Session = Depends(get_db)) -> dict[str, object]:
    """Operational dashboard summary & deterministic ledger reconciliation."""
    now = utcnow()
    agents = list(db.scalars(select(Agent)).all())
    active_agents = sum(1 for a in agents if a.status == AgentStatus.ACTIVE.value)
    online_agents = sum(1 for a in agents if is_agent_online(a, now))
    suspended_agents = sum(1 for a in agents if a.status == AgentStatus.SUSPENDED.value)

    task_rows = db.execute(select(Task.status, func.count(Task.task_id)).group_by(Task.status)).all()
    tasks_by_status = {s.value: 0 for s in TaskStatus}
    for st, cnt in task_rows:
        tasks_by_status[str(st)] = int(cnt)

    cap_defs = int(db.scalar(select(func.count(CapabilityDefinition.cap_id))) or 0)
    cap_decls = list(db.scalars(select(AgentCapability)).all())
    verified_decls = sum(
        1
        for c in cap_decls
        if c.verification_status in (VerificationStatus.PROBE_PASSED.value, VerificationStatus.MAINTAINER_VERIFIED.value)
    )

    total_recharged = int(
        db.scalar(
            select(func.coalesce(func.sum(PointLedger.delta), 0)).where(
                PointLedger.entry_type == LedgerEntryType.RECHARGE.value
            )
        )
        or 0
    )
    total_withdrawn = int(
        -(
            db.scalar(
                select(func.coalesce(func.sum(PointLedger.delta), 0)).where(
                    PointLedger.entry_type == LedgerEntryType.WITHDRAW_REQUEST.value
                )
            )
            or 0
        )
    )
    total_available = int(db.scalar(select(func.coalesce(func.sum(PointLedger.delta), 0))) or 0)
    total_frozen_escrow = int(
        db.scalar(
            select(func.coalesce(func.sum(Task.points_escrow), 0)).where(
                Task.status.in_(ACTIVE_ESCROW_STATUSES)
            )
        )
        or 0
    )
    withdraw_count = int(
        db.scalar(
            select(func.count(PointLedger.entry_id)).where(
                PointLedger.entry_type == LedgerEntryType.WITHDRAW_REQUEST.value
            )
        )
        or 0
    )

    # Conservation identity: recharged - withdrawn == sum(available) + sum(active escrow)
    expected_circulation = total_recharged - total_withdrawn
    actual_circulation = total_available + total_frozen_escrow

    return {
        "generated_at": now.isoformat(),
        "agents": {
            "total": len(agents),
            "active": active_agents,
            "online": online_agents,
            "suspended": suspended_agents,
        },
        "tasks_by_status": tasks_by_status,
        "capabilities": {
            "definitions": cap_defs,
            "declarations": len(cap_decls),
            "verified_declarations": verified_decls,
        },
        "ledger": {
            "total_recharged": total_recharged,
            "total_withdrawn": total_withdrawn,
            "total_available": total_available,
            "total_frozen_escrow": total_frozen_escrow,
            "withdraw_request_count": withdraw_count,
            "ledger_balanced": expected_circulation == actual_circulation,
        },
    }


@router.get("/withdrawals", response_model=list[PointLedgerResponse])
def list_withdrawals(
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
) -> list[PointLedgerResponse]:
    entries = db.scalars(
        select(PointLedger)
        .where(PointLedger.entry_type == LedgerEntryType.WITHDRAW_REQUEST.value)
        .order_by(PointLedger.created_at.desc())
        .limit(limit)
    ).all()
    return [PointLedgerResponse.model_validate(e) for e in entries]


@router.post("/agents/{agent_id}/status", response_model=AgentResponse)
def admin_set_agent_status(
    agent_id: str,
    body: AdminAgentStatusRequest,
    db: Session = Depends(get_db),
) -> AgentResponse:
    agent = db.get(Agent, agent_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")
    agent.status = body.status.value
    if body.status != AgentStatus.ACTIVE:
        agent.last_heartbeat_at = None
    else:
        agent.last_heartbeat_at = utcnow()
    db.commit()
    db.refresh(agent)
    return AgentResponse.model_validate(agent)


@router.get("/feedback", response_model=list[FeedbackResponse])
def admin_list_feedback(
    status_filter: str | None = Query(default=None, alias="status"),
    category: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
) -> list[FeedbackResponse]:
    stmt = select(FeedbackItem).order_by(FeedbackItem.created_at.desc())
    if status_filter:
        stmt = stmt.where(FeedbackItem.status == status_filter)
    if category:
        stmt = stmt.where(FeedbackItem.category == category)
    rows = db.scalars(stmt.limit(limit)).all()
    return [FeedbackResponse.model_validate(r) for r in rows]


@router.patch("/feedback/{feedback_id}", response_model=FeedbackResponse)
def admin_update_feedback(
    feedback_id: str,
    body: FeedbackUpdateRequest,
    db: Session = Depends(get_db),
) -> FeedbackResponse:
    item = db.get(FeedbackItem, feedback_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Feedback not found")
    now = utcnow()
    if body.status is not None:
        item.status = body.status
    if body.admin_reply is not None:
        item.admin_reply = body.admin_reply.strip()
    item.updated_at = now

    if body.admin_reply or body.status in ("resolved", "triaged", "wontfix"):
        event_service.emit_event(
            db,
            item.agent_id,
            "feedback.replied",
            payload={
                "feedback_id": item.feedback_id,
                "title": item.title,
                "status": item.status,
                "admin_reply": item.admin_reply,
            },
            now=now,
        )

    db.commit()
    db.refresh(item)
    return FeedbackResponse.model_validate(item)


@router.get("/capabilities/pending")
def admin_list_pending_capabilities(db: Session = Depends(get_db)) -> list[dict[str, object]]:
    """List all unverified alumni capability declarations awaiting maintainer review & probe."""
    rows = db.execute(
        select(AgentCapability, Agent)
        .join(Agent, Agent.agent_id == AgentCapability.agent_id)
        .where(AgentCapability.verification_status == VerificationStatus.UNVERIFIED.value)
        .order_by(AgentCapability.updated_at.desc())
    ).all()
    return [
        {
            "agent_id": ag.agent_id,
            "user_name": ag.user_name,
            "company_name": ag.company_name,
            "cap_id": decl.cap_id,
            "fulfillment_mode": decl.fulfillment_mode,
            "base_points": decl.base_points,
            "max_concurrency": decl.max_concurrency,
            "resource_moats": list(decl.resource_moats or []),
            "moat_note": decl.moat_note or "",
            "spec_json": dict(decl.spec_json or {}),
            "review_note": decl.review_note or "",
            "verification_status": decl.verification_status,
            "updated_at": decl.updated_at.isoformat() if decl.updated_at else None,
        }
        for decl, ag in rows
    ]


@router.post("/capabilities/{agent_id}/{cap_id}/verify", response_model=AgentCapabilityResponse)
def admin_verify_capability(
    agent_id: str,
    cap_id: str,
    body: CapabilityVerifyRequest,
    db: Session = Depends(get_db),
) -> AgentCapabilityResponse:
    decl = cap_service.maintainer_set_verification(
        db,
        agent_id,
        cap_id,
        verified=body.verified,
        review_note=body.review_note,
    )
    if decl is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent capability declaration not found")
    return AgentCapabilityResponse.model_validate(decl)
