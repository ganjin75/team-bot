import pytest
from sqlalchemy.orm import Session

from app.models import Agent
from app.services import ledger


def test_recharge_freeze_release_and_refund(db_session: Session) -> None:
    demand = Agent(user_name="张总", role="alumni")
    provider = Agent(user_name="李律师", role="alumni")
    db_session.add_all([demand, provider])
    db_session.commit()

    ledger.recharge(db_session, demand.agent_id, 100, note="Initial")
    assert ledger.get_available_balance(db_session, demand.agent_id) == 100

    ledger.freeze_escrow(db_session, demand.agent_id, "tsk_1", 60)
    assert ledger.get_available_balance(db_session, demand.agent_id) == 40

    with pytest.raises(ledger.InsufficientPointsError):
        ledger.freeze_escrow(db_session, demand.agent_id, "tsk_2", 50)

    ledger.release_escrow(db_session, provider.agent_id, "tsk_1", 60)
    assert ledger.get_available_balance(db_session, provider.agent_id) == 60

    ledger.refund_escrow(db_session, demand.agent_id, "tsk_1", 60)
    assert ledger.get_available_balance(db_session, demand.agent_id) == 100
