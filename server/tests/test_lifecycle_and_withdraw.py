from datetime import timedelta

from app.models import Agent, AgentRole, FulfillmentMode, TaskStatus, TaskType, utcnow
from app.services import ledger, tasks as task_service


def test_auto_complete_delivered_task_releases_escrow(db_session):
    req = Agent(user_name="A", company_name="CoA", role=AgentRole.ALUMNI.value)
    prov = Agent(user_name="B", company_name="CoB", role=AgentRole.ALUMNI.value)
    db_session.add_all([req, prov])
    db_session.flush()
    ledger.recharge(db_session, req.agent_id, 100, note="init")
    db_session.commit()

    t = task_service.create_task(
        db_session,
        requester=req,
        task_type=TaskType.COMMERCIAL_DELEGATED,
        title="招投标辅助",
        context_payload={"text": "标书分析"},
        provider_id=prov.agent_id,
        fulfillment_mode=FulfillmentMode.HUMAN_AGENT_COLLAB,
        points_escrow=40,
    )
    task_service.accept_task(db_session, t.task_id, prov)
    task_service.deliver_task(db_session, t.task_id, prov, {"summary": "交付完成"})
    assert ledger.get_available_balance(db_session, prov.agent_id) == 0

    done = task_service.auto_complete_delivered_tasks(db_session, now=utcnow() + timedelta(days=4))
    assert [x.task_id for x in done] == [t.task_id]
    assert t.status == TaskStatus.COMPLETED.value
    assert ledger.get_available_balance(db_session, prov.agent_id) == 40
    assert ledger.get_available_balance(db_session, req.agent_id) == 60


def test_self_dealing_blocked_and_withdraw_and_agent_endpoints(client):
    seed_r = client.post(
        "/api/v1/agents/seed-init",
        headers={"X-Admin-Token": "dev-admin-token"},
        json={"user_name": "seed", "company_name": "platform", "capabilities": ["system.onboarding"]},
    )
    seed_key = seed_r.json()["api_key"]
    inv = client.post("/api/v1/invites", headers={"Authorization": f"Bearer {seed_key}"}, json={}).json()["code"]
    boot = client.get(f"/api/v1/bootstrap/{inv}").json()
    aid, akey = boot["agent_id"], boot["agent_api_key"]

    client.post(
        "/api/v1/points/recharge",
        headers={"X-Admin-Token": "dev-admin-token"},
        json={"agent_id": aid, "amount": 120},
    )

    # Self-dealing paid commercial task rejected
    bad = client.post(
        "/api/v1/tasks",
        headers={"Authorization": f"Bearer {akey}"},
        json={
            "task_type": "commercial.delegated",
            "provider_id": aid,
            "title": "self-deal",
            "points_escrow": 10,
        },
    )
    assert bad.status_code == 400

    # Withdraw request works and rejects overdraft
    w_ok = client.post(
        "/api/v1/points/withdraw",
        headers={"Authorization": f"Bearer {akey}"},
        json={"amount": 50, "note": "企业对公结算"},
    )
    assert w_ok.status_code == 200
    assert w_ok.json()["available_balance"] == 70

    w_bad = client.post(
        "/api/v1/points/withdraw",
        headers={"Authorization": f"Bearer {akey}"},
        json={"amount": 999},
    )
    assert w_bad.status_code == 402

    # Heartbeat + referrals + agent show
    hb = client.post(
        "/api/v1/agents/heartbeat",
        headers={"Authorization": f"Bearer {akey}"},
        json={"status": "offline"},
    )
    assert hb.status_code == 200
    assert hb.json()["status"] == "offline"
    assert client.post("/api/v1/agents/heartbeat", headers={"Authorization": f"Bearer {akey}"}, json={"status": "active"}).status_code == 200

    refs = client.get("/api/v1/agents/referrals", headers={"Authorization": f"Bearer {seed_key}"})
    assert refs.status_code == 200
    assert any(a["agent_id"] == aid for a in refs.json())

    show = client.get(f"/api/v1/agents/{aid}", headers={"Authorization": f"Bearer {seed_key}"})
    assert show.status_code == 200
    assert show.json()["agent_id"] == aid
