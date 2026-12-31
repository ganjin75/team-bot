from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_agent, require_admin_token
from app.database import get_db
from app.models import Agent, PointLedger
from app.schemas import (
    PointBalanceResponse,
    PointLedgerResponse,
    PointRechargeRequest,
    PointWithdrawRequest,
)
from app.services import idempotency, ledger

router = APIRouter(prefix="/points", tags=["points"])


@router.get("/balance", response_model=PointBalanceResponse)
def get_balance(
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> PointBalanceResponse:
    return PointBalanceResponse(
        agent_id=agent.agent_id,
        available_balance=ledger.get_available_balance(db, agent.agent_id),
        frozen_escrow=ledger.get_frozen_escrow(db, agent.agent_id),
    )


@router.get("/ledger", response_model=list[PointLedgerResponse])
def get_ledger(
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> list[PointLedgerResponse]:
    entries = db.scalars(
        select(PointLedger)
        .where(PointLedger.agent_id == agent.agent_id)
        .order_by(PointLedger.created_at.desc())
    ).all()
    return [PointLedgerResponse.model_validate(e) for e in entries]


@router.post("/withdraw", response_model=PointBalanceResponse)
def withdraw_points(
    body: PointWithdrawRequest,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> PointBalanceResponse:
    """Request offline corporate settlement/withdrawal of available points."""
    try:
        ledger.request_withdraw(db, agent.agent_id, body.amount, note=body.note)
    except ledger.InsufficientPointsError as exc:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=str(exc)) from exc
    db.commit()
    return PointBalanceResponse(
        agent_id=agent.agent_id,
        available_balance=ledger.get_available_balance(db, agent.agent_id),
        frozen_escrow=ledger.get_frozen_escrow(db, agent.agent_id),
    )


@router.post(
    "/recharge",
    response_model=PointBalanceResponse,
    dependencies=[Depends(require_admin_token)],
)
def admin_recharge(
    body: PointRechargeRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
):
    """Offline/manual corporate accounting recharge (MVP rule: no online cash pool)."""
    cached = idempotency.get_cached(db, idempotency_key, "__admin__", "POST", "/api/v1/points/recharge")
    if cached is not None:
        return JSONResponse(status_code=cached.status_code, content=cached.response_body)

    if not body.agent_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="agent_id is required")
    target = db.get(Agent, body.agent_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target agent not found")

    ledger.recharge(db, target.agent_id, body.amount, note=body.note)
    db.commit()
    resp = PointBalanceResponse(
        agent_id=target.agent_id,
        available_balance=ledger.get_available_balance(db, target.agent_id),
        frozen_escrow=ledger.get_frozen_escrow(db, target.agent_id),
    )
    idempotency.store_response(
        db,
        idempotency_key,
        "__admin__",
        "POST",
        "/api/v1/points/recharge",
        status.HTTP_200_OK,
        resp.model_dump(mode="json"),
    )
    return resp
