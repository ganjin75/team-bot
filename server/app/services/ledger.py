from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Agent, LedgerEntryType, PointLedger, Task, TaskStatus


class InsufficientPointsError(ValueError):
    def __init__(self, agent_id: str, required: int, available: int) -> None:
        self.agent_id = agent_id
        self.required = required
        self.available = available
        super().__init__(
            f"Agent '{agent_id}' has insufficient points: required={required}, available={available}"
        )


ACTIVE_ESCROW_STATUSES = (
    TaskStatus.CREATED.value,
    TaskStatus.PENDING_ACCEPT.value,
    TaskStatus.IN_PROGRESS.value,
    TaskStatus.INPUT_REQUIRED.value,
    TaskStatus.DELIVERED.value,
)


def get_available_balance(db: Session, agent_id: str) -> int:
    total = db.scalar(
        select(func.coalesce(func.sum(PointLedger.delta), 0)).where(PointLedger.agent_id == agent_id)
    )
    return int(total or 0)


def get_frozen_escrow(db: Session, agent_id: str) -> int:
    total = db.scalar(
        select(func.coalesce(func.sum(Task.points_escrow), 0)).where(
            Task.requester_id == agent_id,
            Task.status.in_(ACTIVE_ESCROW_STATUSES),
        )
    )
    return int(total or 0)


def recharge(db: Session, agent_id: str, amount: int, note: str = "Manual recharge") -> PointLedger:
    if amount <= 0:
        raise ValueError("Recharge amount must be positive")
    entry = PointLedger(
        agent_id=agent_id,
        entry_type=LedgerEntryType.RECHARGE.value,
        delta=amount,
        note=note,
    )
    db.add(entry)
    db.flush()
    return entry


def _lock_agent_row(db: Session, agent_id: str) -> None:
    """Acquire a row-level lock on the agent row on dialects supporting FOR UPDATE (PostgreSQL)."""
    bind = db.get_bind()
    if bind is not None and bind.dialect.name != "sqlite":
        db.execute(select(Agent.agent_id).where(Agent.agent_id == agent_id).with_for_update()).first()


def freeze_escrow(db: Session, agent_id: str, task_id: str, amount: int) -> PointLedger | None:
    if amount <= 0:
        return None
    _lock_agent_row(db, agent_id)
    available = get_available_balance(db, agent_id)
    if available < amount:
        raise InsufficientPointsError(agent_id=agent_id, required=amount, available=available)
    entry = PointLedger(
        agent_id=agent_id,
        entry_type=LedgerEntryType.ESCROW_FREEZE.value,
        delta=-amount,
        task_id=task_id,
        note=f"Escrow freeze for task {task_id}",
    )
    db.add(entry)
    db.flush()
    return entry


def release_escrow(db: Session, provider_id: str, task_id: str, amount: int) -> PointLedger | None:
    if amount <= 0:
        return None
    entry = PointLedger(
        agent_id=provider_id,
        entry_type=LedgerEntryType.ESCROW_RELEASE.value,
        delta=amount,
        task_id=task_id,
        note=f"Escrow release for completed task {task_id}",
    )
    db.add(entry)
    db.flush()
    return entry


def refund_escrow(
    db: Session, requester_id: str, task_id: str, amount: int, note: str = "Escrow refund"
) -> PointLedger | None:
    if amount <= 0:
        return None
    entry = PointLedger(
        agent_id=requester_id,
        entry_type=LedgerEntryType.REFUND.value,
        delta=amount,
        task_id=task_id,
        note=note,
    )
    db.add(entry)
    db.flush()
    return entry


def request_withdraw(
    db: Session, agent_id: str, amount: int, note: str = "Offline corporate settlement request"
) -> PointLedger:
    if amount <= 0:
        raise ValueError("Withdraw amount must be positive")
    _lock_agent_row(db, agent_id)
    available = get_available_balance(db, agent_id)
    if available < amount:
        raise InsufficientPointsError(agent_id=agent_id, required=amount, available=available)
    entry = PointLedger(
        agent_id=agent_id,
        entry_type=LedgerEntryType.WITHDRAW_REQUEST.value,
        delta=-amount,
        note=note,
    )
    db.add(entry)
    db.flush()
    return entry
