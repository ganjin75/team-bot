from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from app.models import Agent, AgentRole, FulfillmentMode, TaskStatus, TaskType, utcnow
from app.services import ledger, tasks as task_service
from app.validators import SchemaValidationFailed


def _make_agents(db: Session) -> tuple[Agent, Agent, Agent]:
    seed = Agent(
        user_name="入驻种子",
        role=AgentRole.SEED_SYSTEM.value,
        capabilities=["system.onboarding"],
    )
    demand = Agent(user_name="王总", role=AgentRole.ALUMNI.value, capabilities=["resource_intro"])
    provider = Agent(
        user_name="陈法务",
        role=AgentRole.ALUMNI.value,
        capabilities=["contract_review"],
    )
    db.add_all([seed, demand, provider])
    db.commit()
    return seed, demand, provider


def test_commercial_task_full_lifecycle(db_session: Session) -> None:
    _, demand, provider = _make_agents(db_session)
    ledger.recharge(db_session, demand.agent_id, 100)
    db_session.commit()

    task = task_service.create_task(
        db_session,
        requester=demand,
        task_type=TaskType.COMMERCIAL_DELEGATED,
        provider_id=provider.agent_id,
        fulfillment_mode=FulfillmentMode.HUMAN_AGENT_COLLAB,
        title="采购合同风险初筛",
        context_payload={"text": "请审核附件采购合同", "attachments": ["https://oss.example/c.pdf"]},
        points_escrow=50,
    )
    assert task.status == TaskStatus.PENDING_ACCEPT.value
    assert task.fulfillment_mode == FulfillmentMode.HUMAN_AGENT_COLLAB.value
    assert ledger.get_available_balance(db_session, demand.agent_id) == 50
    assert ledger.get_frozen_escrow(db_session, demand.agent_id) == 50

    polled = task_service.poll_tasks(db_session, provider)
    assert [t.task_id for t in polled] == [task.task_id]

    # Provider must accept before delivering in human_in_the_loop mode
    with pytest.raises(task_service.TaskTransitionError):
        task_service.deliver_task(db_session, task.task_id, provider, {"summary": "early"})

    task = task_service.accept_task(db_session, task.task_id, provider)
    assert task.status == TaskStatus.IN_PROGRESS.value

    # Schema validation rejects invalid deliverable
    with pytest.raises(SchemaValidationFailed):
        task_service.deliver_task(db_session, task.task_id, provider, {"summary": ""})

    task = task_service.deliver_task(
        db_session,
        task.task_id,
        provider,
        {"summary": "发现2处付款节点与违约金风险", "reviewer_confirmed": True},
    )
    assert task.status == TaskStatus.DELIVERED.value

    # Provider cannot complete the task
    with pytest.raises(task_service.TaskPermissionError):
        task_service.complete_task(db_session, task.task_id, provider)

    task = task_service.complete_task(db_session, task.task_id, demand)
    assert task.status == TaskStatus.COMPLETED.value
    assert ledger.get_available_balance(db_session, demand.agent_id) == 50
    assert ledger.get_frozen_escrow(db_session, demand.agent_id) == 0
    # Peer symmetry: provider (陈法务) can also request a human_only resource-intro task from demand (王总)
    intro_task = task_service.create_task(
        db_session,
        requester=provider,
        task_type=TaskType.COMMERCIAL_DELEGATED,
        provider_id=demand.agent_id,
        fulfillment_mode=FulfillmentMode.HUMAN_ONLY,
        title="华东工业机器人供应链负责人引荐",
        context_payload={"text": "希望引荐目标车企采购负责人对接"},
        points_escrow=20,
    )
    assert intro_task.fulfillment_mode == FulfillmentMode.HUMAN_ONLY.value
    task_service.accept_task(db_session, intro_task.task_id, demand)
    task_service.deliver_task(
        db_session,
        intro_task.task_id,
        demand,
        {"summary": "已拉微信群完成双方负责人引荐对接", "reviewer_confirmed": True},
    )
    task_service.complete_task(db_session, intro_task.task_id, provider)
    assert ledger.get_available_balance(db_session, demand.agent_id) == 70
    assert ledger.get_available_balance(db_session, provider.agent_id) == 30


def test_lease_expiration_refunds_escrow(db_session: Session) -> None:
    _, demand, provider = _make_agents(db_session)
    ledger.recharge(db_session, demand.agent_id, 80)
    db_session.commit()

    task = task_service.create_task(
        db_session,
        requester=demand,
        task_type=TaskType.COMMERCIAL_DELEGATED,
        provider_id=provider.agent_id,
        title="紧急标书检查",
        context_payload={"text": "60秒超时测试"},
        points_escrow=30,
        lease_seconds=10,
    )
    assert ledger.get_available_balance(db_session, demand.agent_id) == 50

    future = utcnow() + timedelta(seconds=30)
    expired = task_service.expire_stale_leases(db_session, now=future)
    assert [t.task_id for t in expired] == [task.task_id]

    db_session.refresh(task)
    assert task.status == TaskStatus.EXPIRED.value
    assert ledger.get_available_balance(db_session, demand.agent_id) == 80
    assert ledger.get_frozen_escrow(db_session, demand.agent_id) == 0


def test_cancel_task_refunds_escrow(db_session: Session) -> None:
    _, demand, provider = _make_agents(db_session)
    ledger.recharge(db_session, demand.agent_id, 100)
    db_session.commit()

    task = task_service.create_task(
        db_session,
        requester=demand,
        task_type=TaskType.COMMERCIAL_DELEGATED,
        provider_id=provider.agent_id,
        title="可取消任务",
        context_payload={"text": "取消测试"},
        points_escrow=40,
    )
    assert ledger.get_available_balance(db_session, demand.agent_id) == 60

    cancelled = task_service.cancel_task(db_session, task.task_id, provider)
    assert cancelled.status == TaskStatus.CANCELLED.value
    assert ledger.get_available_balance(db_session, demand.agent_id) == 100


def test_onboarding_auto_assign_and_profile_update(db_session: Session) -> None:
    seed, demand, _ = _make_agents(db_session)

    task = task_service.create_task(
        db_session,
        requester=demand,
        task_type=TaskType.SYSTEM_ONBOARDING,
        title="新校友入驻建档",
        context_payload={"text": "XX精密制造有限公司"},
    )
    assert task.provider_id == seed.agent_id
    assert task.status == TaskStatus.PENDING_ACCEPT.value
    assert task.result_schema_id == "onboarding_v1"

    task = task_service.accept_task(db_session, task.task_id, seed)
    profile = {
        "company_name": "XX精密制造有限公司",
        "industry_tags": ["精密制造", "工业自动化"],
        "main_business": "精密数控加工与自动化产线集成",
        "summary": "华东区域高新技术制造企业。",
    }
    task = task_service.deliver_task(db_session, task.task_id, seed, profile)
    assert task.status == TaskStatus.DELIVERED.value

    # Draft must NOT overwrite public agent directory before owner confirms
    db_session.refresh(demand)
    assert demand.company_name == ""
    assert demand.company_profile == {}

    task = task_service.complete_task(
        db_session,
        task.task_id,
        demand,
        confirmed_profile={"user_name": "王总"},
    )
    assert task.status == TaskStatus.COMPLETED.value

    db_session.refresh(demand)
    assert demand.user_name == "王总"
    assert demand.company_name == "XX精密制造有限公司"
    assert demand.company_profile["industry_tags"] == ["精密制造", "工业自动化"]
    assert demand.company_profile["draft_status"] == "confirmed"
