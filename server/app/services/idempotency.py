from typing import Any

from sqlalchemy.orm import Session

from app.models import IdempotencyRecord, utcnow


def get_cached(db: Session, key: str | None, agent_id: str, method: str, path: str) -> IdempotencyRecord | None:
    if not key:
        return None
    rec = db.get(IdempotencyRecord, (key, agent_id))
    if rec and rec.method == method and rec.path == path:
        return rec
    return None


def store_response(
    db: Session,
    key: str | None,
    agent_id: str,
    method: str,
    path: str,
    status_code: int,
    response_body: dict[str, Any],
) -> None:
    if not key:
        return
    rec = IdempotencyRecord(
        key=key,
        agent_id=agent_id,
        method=method,
        path=path,
        status_code=status_code,
        response_body=response_body,
        created_at=utcnow(),
    )
    db.merge(rec)
    db.commit()
