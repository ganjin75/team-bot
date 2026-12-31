from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AgentEvent, utcnow


def emit_event(
    db: Session,
    agent_id: str,
    event_type: str,
    *,
    task_id: str | None = None,
    payload: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> AgentEvent:
    event = AgentEvent(
        agent_id=agent_id,
        event_type=event_type,
        task_id=task_id,
        payload=payload or {},
        created_at=now or utcnow(),
    )
    db.add(event)
    db.flush()
    return event


def poll_events(db: Session, agent_id: str, limit: int = 50) -> list[AgentEvent]:
    stmt = (
        select(AgentEvent)
        .where(AgentEvent.agent_id == agent_id, AgentEvent.acked_at.is_(None))
        .order_by(AgentEvent.created_at.asc())
        .limit(limit)
    )
    return list(db.scalars(stmt).all())


def ack_event(db: Session, event_id: str, agent_id: str) -> AgentEvent | None:
    event = db.get(AgentEvent, event_id)
    if event is None or event.agent_id != agent_id:
        return None
    if event.acked_at is None:
        event.acked_at = utcnow()
        db.commit()
        db.refresh(event)
    return event
