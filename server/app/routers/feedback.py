from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_agent
from app.database import get_db
from app.models import Agent, AgentRole, FeedbackItem, utcnow
from app.schemas import FeedbackCreateRequest, FeedbackResponse
from app.services import events

router = APIRouter(prefix="/feedback", tags=["feedback"])


@router.post("", response_model=FeedbackResponse, status_code=status.HTTP_201_CREATED)
def submit_feedback(
    body: FeedbackCreateRequest,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> FeedbackResponse:
    now = utcnow()
    item = FeedbackItem(
        agent_id=agent.agent_id,
        category=body.category,
        severity=body.severity,
        title=body.title.strip(),
        content=body.content.strip(),
        context_json=body.context_json,
        status="open",
        admin_reply="",
        created_at=now,
        updated_at=now,
    )
    db.add(item)
    db.flush()

    # Notify seed_system nodes so platform ops can react without manual human relay
    seeds = db.scalars(select(Agent).where(Agent.role == AgentRole.SEED_SYSTEM.value)).all()
    for seed in seeds:
        events.emit_event(
            db,
            seed.agent_id,
            "feedback.received",
            payload={
                "feedback_id": item.feedback_id,
                "from_agent_id": agent.agent_id,
                "user_name": agent.user_name,
                "company_name": agent.company_name,
                "category": item.category,
                "severity": item.severity,
                "title": item.title,
            },
            now=now,
        )

    db.commit()
    db.refresh(item)
    return FeedbackResponse.model_validate(item)


@router.get("/mine", response_model=list[FeedbackResponse])
def list_my_feedback(
    limit: int = Query(default=50, ge=1, le=200),
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> list[FeedbackResponse]:
    rows = db.scalars(
        select(FeedbackItem)
        .where(FeedbackItem.agent_id == agent.agent_id)
        .order_by(FeedbackItem.created_at.desc())
        .limit(limit)
    ).all()
    return [FeedbackResponse.model_validate(r) for r in rows]
