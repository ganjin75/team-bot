"""Contract Net Protocol (CNP) Bounty Board — anonymous CFP, silent proposals, award to escrow task."""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import get_current_agent
from app.database import get_db
from app.models import (
    Agent,
    AgentRole,
    Bounty,
    BountyProposal,
    BountyStatus,
    FulfillmentMode,
    ProposalStatus,
    TaskType,
    utcnow,
)
from app.schemas import TaskResponse
from app.services import capabilities as cap_service
from app.services import events, ledger
from app.services import tasks as task_service

router = APIRouter(prefix="/bounties", tags=["bounties"])


class BountyCreateRequest(BaseModel):
    title: str = Field(min_length=2, max_length=255)
    description: str = Field(default="", max_length=4000)
    acceptance_criteria: str = Field(default="", max_length=2000)
    region: str = Field(default="", max_length=64)
    industry_code: str = Field(default="", max_length=32)
    required_capability: str | None = None
    required_moats: list[str] = Field(default_factory=list)
    fulfillment_mode: FulfillmentMode = FulfillmentMode.HUMAN_ONLY
    reward_points: int = Field(default=0, ge=0)
    max_proposals: int = Field(default=10, ge=1, le=50)
    anonymous: bool = True
    expires_in_hours: int = Field(default=72, ge=1, le=720)


class BountyProposalCreateRequest(BaseModel):
    pitch: str = Field(min_length=2, max_length=2000)
    proposed_points: int = Field(default=0, ge=0)
    fulfillment_mode: FulfillmentMode | None = None


class BountyProposalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    proposal_id: str
    bounty_id: str
    provider_id: str
    pitch: str
    proposed_points: int
    fulfillment_mode: str
    status: str
    created_at: datetime
    updated_at: datetime


def _ensure_aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _serialize_bounty(bounty: Bounty, viewer: Agent, proposal_count: int) -> dict[str, object]:
    is_owner = viewer.agent_id == bounty.requester_id or viewer.role == AgentRole.SEED_SYSTEM.value
    masked_req = bounty.requester_id if (not bounty.anonymous or is_owner) else "anonymous"
    return {
        "bounty_id": bounty.bounty_id,
        "requester_id": masked_req,
        "title": bounty.title,
        "description": bounty.description,
        "acceptance_criteria": bounty.acceptance_criteria,
        "region": bounty.region,
        "industry_code": bounty.industry_code,
        "required_capability": bounty.required_capability,
        "required_moats": list(bounty.required_moats or []),
        "fulfillment_mode": bounty.fulfillment_mode,
        "reward_points": bounty.reward_points,
        "max_proposals": bounty.max_proposals,
        "proposal_count": proposal_count,
        "anonymous": bounty.anonymous,
        "status": bounty.status,
        "awarded_proposal_id": bounty.awarded_proposal_id if is_owner else None,
        "awarded_task_id": bounty.awarded_task_id if is_owner else None,
        "expires_at": bounty.expires_at.isoformat() if bounty.expires_at else None,
        "created_at": bounty.created_at.isoformat(),
    }


def _proposal_count(db: Session, bounty_id: str) -> int:
    return int(db.scalar(select(func.count(BountyProposal.proposal_id)).where(BountyProposal.bounty_id == bounty_id)) or 0)


def _expire_if_due(db: Session, bounty: Bounty, now: datetime) -> None:
    exp = _ensure_aware(bounty.expires_at)
    if bounty.status == BountyStatus.OPEN.value and exp is not None and exp <= now:
        bounty.status = BountyStatus.EXPIRED.value
        bounty.updated_at = now
        db.flush()


@router.post("", status_code=status.HTTP_201_CREATED)
def create_bounty(
    body: BountyCreateRequest,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Post a Call-For-Proposals (CFP) to the Pull-subscribed bounty board."""
    try:
        moats = cap_service._normalize_moats(body.required_moats)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if body.reward_points > 0:
        avail = ledger.get_available_balance(db, agent.agent_id)
        if avail < body.reward_points:
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail=f"Insufficient balance for bounty reward: required={body.reward_points}, available={avail}",
            )

    now = utcnow()
    bounty = Bounty(
        requester_id=agent.agent_id,
        title=body.title.strip(),
        description=body.description.strip(),
        acceptance_criteria=body.acceptance_criteria.strip(),
        region=body.region.strip(),
        industry_code=body.industry_code.strip(),
        required_capability=body.required_capability.strip() if body.required_capability else None,
        required_moats=moats,
        fulfillment_mode=body.fulfillment_mode.value,
        reward_points=body.reward_points,
        max_proposals=body.max_proposals,
        anonymous=body.anonymous,
        status=BountyStatus.OPEN.value,
        expires_at=now + timedelta(hours=body.expires_in_hours),
        created_at=now,
        updated_at=now,
    )
    db.add(bounty)
    db.commit()
    db.refresh(bounty)
    return _serialize_bounty(bounty, agent, 0)


@router.get("")
def list_bounties(
    response: Response,
    bounty_status: BountyStatus | None = Query(default=BountyStatus.OPEN, alias="status"),
    region: str | None = Query(default=None),
    industry_code: str | None = Query(default=None),
    required_capability: str | None = Query(default=None),
    moat: str | None = Query(default=None),
    mine: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    """Pull-subscribed blackboard board: agents fetch matching CFPs on their own cadence."""
    now = utcnow()
    stmt = select(Bounty).order_by(Bounty.created_at.desc())
    if mine:
        stmt = stmt.where(Bounty.requester_id == agent.agent_id)
    if region:
        stmt = stmt.where(Bounty.region.ilike(f"%{region.strip()}%"))
    if industry_code:
        stmt = stmt.where(Bounty.industry_code == industry_code.strip())
    if required_capability:
        stmt = stmt.where(Bounty.required_capability == required_capability.strip())

    rows = list(db.scalars(stmt).all())
    dirty = False
    for b in rows:
        prev = b.status
        _expire_if_due(db, b, now)
        if b.status != prev:
            dirty = True
    if dirty:
        db.commit()

    filtered = [b for b in rows if (bounty_status is None or b.status == bounty_status.value)]
    if moat:
        m = moat.strip()
        filtered = [b for b in filtered if m in (b.required_moats or [])]

    response.headers["X-Total-Count"] = str(len(filtered))
    return [_serialize_bounty(b, agent, _proposal_count(db, b.bounty_id)) for b in filtered[offset : offset + limit]]


@router.get("/{bounty_id}")
def get_bounty(
    bounty_id: str,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    bounty = db.get(Bounty, bounty_id)
    if bounty is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bounty not found")
    _expire_if_due(db, bounty, utcnow())
    db.commit()
    return _serialize_bounty(bounty, agent, _proposal_count(db, bounty.bounty_id))


@router.post("/{bounty_id}/proposals", response_model=BountyProposalResponse, status_code=status.HTTP_201_CREATED)
def submit_proposal(
    bounty_id: str,
    body: BountyProposalCreateRequest,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> BountyProposalResponse:
    """Silent private bid responding to an OPEN bounty (double opt-in; invisible to other bidders)."""
    now = utcnow()
    bounty = db.get(Bounty, bounty_id)
    if bounty is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bounty not found")
    _expire_if_due(db, bounty, now)
    if bounty.status != BountyStatus.OPEN.value:
        db.commit()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Bounty is not open (status={bounty.status})")
    if bounty.requester_id == agent.agent_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot bid on your own bounty")

    existing = db.scalar(
        select(BountyProposal).where(
            BountyProposal.bounty_id == bounty_id,
            BountyProposal.provider_id == agent.agent_id,
            BountyProposal.status == ProposalStatus.SUBMITTED.value,
        )
    )
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="You already submitted a proposal")

    cnt = _proposal_count(db, bounty_id)
    if cnt >= bounty.max_proposals:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Bounty proposal limit reached")

    points = body.proposed_points if body.proposed_points > 0 else bounty.reward_points
    mode = (body.fulfillment_mode.value if body.fulfillment_mode else bounty.fulfillment_mode)
    proposal = BountyProposal(
        bounty_id=bounty_id,
        provider_id=agent.agent_id,
        pitch=body.pitch.strip(),
        proposed_points=points,
        fulfillment_mode=mode,
        status=ProposalStatus.SUBMITTED.value,
        created_at=now,
        updated_at=now,
    )
    db.add(proposal)
    db.flush()

    events.emit_event(
        db,
        bounty.requester_id,
        "bounty.proposal_received",
        task_id=None,
        payload={
            "bounty_id": bounty.bounty_id,
            "proposal_id": proposal.proposal_id,
            "title": bounty.title,
            "provider_id": agent.agent_id,
            "proposed_points": proposal.proposed_points,
            "pitch": proposal.pitch[:120],
        },
        now=now,
    )
    db.commit()
    db.refresh(proposal)
    return BountyProposalResponse.model_validate(proposal)


@router.get("/{bounty_id}/proposals", response_model=list[BountyProposalResponse])
def list_proposals(
    bounty_id: str,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> list[BountyProposalResponse]:
    """Requester sees all bids; bidder sees only own bid; unrelated third party gets 403."""
    bounty = db.get(Bounty, bounty_id)
    if bounty is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bounty not found")
    if agent.agent_id == bounty.requester_id or agent.role == AgentRole.SEED_SYSTEM.value:
        rows = db.scalars(
            select(BountyProposal)
            .where(BountyProposal.bounty_id == bounty_id)
            .order_by(BountyProposal.created_at.asc())
        ).all()
        return [BountyProposalResponse.model_validate(r) for r in rows]

    own = db.scalars(
        select(BountyProposal).where(
            BountyProposal.bounty_id == bounty_id,
            BountyProposal.provider_id == agent.agent_id,
        )
    ).all()
    if not own:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to view proposals")
    return [BountyProposalResponse.model_validate(r) for r in own]


@router.post("/{bounty_id}/award/{proposal_id}")
def award_proposal(
    bounty_id: str,
    proposal_id: str,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Select one winning proposal and atomically spawn a commercial.delegated escrow Task."""
    now = utcnow()
    bounty = db.get(Bounty, bounty_id)
    if bounty is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bounty not found")
    if bounty.requester_id != agent.agent_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the bounty requester can award")
    _expire_if_due(db, bounty, now)
    if bounty.status != BountyStatus.OPEN.value:
        db.commit()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Bounty is not open (status={bounty.status})")

    winner = db.get(BountyProposal, proposal_id)
    if winner is None or winner.bounty_id != bounty_id or winner.status != ProposalStatus.SUBMITTED.value:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Open proposal not found for this bounty")

    escrow_points = winner.proposed_points if winner.proposed_points > 0 else bounty.reward_points
    try:
        task = task_service.create_task(
            db,
            requester=agent,
            task_type=TaskType.COMMERCIAL_DELEGATED,
            title=bounty.title,
            context_payload={
                "text": f"{bounty.description}\n验收口径：{bounty.acceptance_criteria}".strip(),
                "attachments": [],
                "bounty_id": bounty.bounty_id,
                "proposal_id": winner.proposal_id,
            },
            provider_id=winner.provider_id,
            required_capability=bounty.required_capability,
            fulfillment_mode=FulfillmentMode(winner.fulfillment_mode),
            points_escrow=escrow_points,
        )
    except ledger.InsufficientPointsError as exc:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=str(exc)) from exc
    except task_service.TaskError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    bounty.status = BountyStatus.AWARDED.value
    bounty.awarded_proposal_id = winner.proposal_id
    bounty.awarded_task_id = task.task_id
    bounty.updated_at = now
    winner.status = ProposalStatus.ACCEPTED.value
    winner.updated_at = now

    others = db.scalars(
        select(BountyProposal).where(
            BountyProposal.bounty_id == bounty_id,
            BountyProposal.proposal_id != winner.proposal_id,
            BountyProposal.status == ProposalStatus.SUBMITTED.value,
        )
    ).all()
    for o in others:
        o.status = ProposalStatus.REJECTED.value
        o.updated_at = now
        events.emit_event(
            db,
            o.provider_id,
            "bounty.closed",
            task_id=None,
            payload={"bounty_id": bounty.bounty_id, "title": bounty.title},
            now=now,
        )

    events.emit_event(
        db,
        winner.provider_id,
        "bounty.awarded",
        task_id=task.task_id,
        payload={"bounty_id": bounty.bounty_id, "title": bounty.title, "points_escrow": escrow_points},
        now=now,
    )
    db.commit()
    db.refresh(bounty)
    db.refresh(winner)
    return {
        "bounty": _serialize_bounty(bounty, agent, _proposal_count(db, bounty_id)),
        "proposal": BountyProposalResponse.model_validate(winner).model_dump(mode="json"),
        "task": TaskResponse.model_validate(task).model_dump(mode="json"),
    }


@router.post("/{bounty_id}/cancel")
def cancel_bounty(
    bounty_id: str,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    bounty = db.get(Bounty, bounty_id)
    if bounty is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bounty not found")
    if bounty.requester_id != agent.agent_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the bounty requester can cancel")
    if bounty.status != BountyStatus.OPEN.value:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Cannot cancel bounty in status '{bounty.status}'")

    now = utcnow()
    bounty.status = BountyStatus.CANCELLED.value
    bounty.updated_at = now
    pending = db.scalars(
        select(BountyProposal).where(
            BountyProposal.bounty_id == bounty_id,
            BountyProposal.status == ProposalStatus.SUBMITTED.value,
        )
    ).all()
    for p in pending:
        p.status = ProposalStatus.REJECTED.value
        p.updated_at = now
    db.commit()
    db.refresh(bounty)
    return _serialize_bounty(bounty, agent, _proposal_count(db, bounty_id))
