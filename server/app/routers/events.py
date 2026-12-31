from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth import get_current_agent
from app.database import get_db
from app.models import Agent
from app.schemas import AgentEventResponse
from app.services import events as event_service
from app.services.skills_manifest import build_skills_manifest

router = APIRouter(prefix="/events", tags=["events"])


class BatchAckRequest(BaseModel):
    event_ids: list[str] = Field(default_factory=list, max_length=200)


@router.get("/poll", response_model=list[AgentEventResponse])
def poll_events(
    limit: int = Query(default=50, ge=1, le=200),
    since: datetime | None = Query(default=None),
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> list[AgentEventResponse]:
    rows = event_service.poll_events(db, agent.agent_id, limit=limit, since=since)
    return [AgentEventResponse.model_validate(r) for r in rows]


@router.get("/digest")
def digest_events(
    limit: int = Query(default=100, ge=1, le=200),
    since: datetime | None = Query(default=None),
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Deterministically group unacked events into owner-decision buckets vs silent updates."""
    rows = event_service.poll_events(db, agent.agent_id, limit=limit, since=since)
    needs_owner_accept: list[dict] = []
    needs_owner_input: list[dict] = []
    needs_owner_review: list[dict] = []
    needs_onboarding_confirm: list[dict] = []
    needs_bounty_selection: list[dict] = []
    silent_updates: list[dict] = []
    event_ids: list[str] = []

    for r in rows:
        item = AgentEventResponse.model_validate(r).model_dump(mode="json")
        event_ids.append(r.event_id)
        et = r.event_type
        if et == "task.assigned":
            needs_owner_accept.append(item)
        elif et == "task.input_required":
            needs_owner_input.append(item)
        elif et in ("task.delivered", "task.revision_requested"):
            needs_owner_review.append(item)
        elif et == "onboarding.draft_ready":
            needs_onboarding_confirm.append(item)
        elif et == "bounty.proposal_received":
            needs_bounty_selection.append(item)
        else:
            silent_updates.append(item)

    action_count = (
        len(needs_owner_accept)
        + len(needs_owner_input)
        + len(needs_owner_review)
        + len(needs_onboarding_confirm)
        + len(needs_bounty_selection)
    )
    manifest = build_skills_manifest()
    return {
        "platform_version": manifest["platform_version"],
        "skills_manifest_hash": manifest["skills_manifest_hash"],
        "total_unacked": len(rows),
        "action_count": action_count,
        "silent_count": len(silent_updates),
        "event_ids": event_ids,
        "needs_owner_accept": needs_owner_accept,
        "needs_owner_input": needs_owner_input,
        "needs_owner_review": needs_owner_review,
        "needs_onboarding_confirm": needs_onboarding_confirm,
        "needs_bounty_selection": needs_bounty_selection,
        "silent_updates": silent_updates,
    }


@router.post("/ack-batch")
def ack_events_batch(
    body: BatchAckRequest,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    acked = event_service.ack_events_batch(db, body.event_ids, agent.agent_id)
    return {"acked_count": len(acked), "acked_event_ids": acked}


@router.post("/{event_id}/ack", response_model=AgentEventResponse)
def ack_event(
    event_id: str,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> AgentEventResponse:
    row = event_service.ack_event(db, event_id, agent.agent_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")
    return AgentEventResponse.model_validate(row)
