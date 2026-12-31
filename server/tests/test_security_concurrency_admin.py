from app.models import Agent, hash_api_key
from app.redis_client import redis_coordinator


def _init_seed_and_two(client):
    seed = client.post(
        "/api/v1/agents/seed-init",
        headers={"X-Admin-Token": "dev-admin-token"},
        json={"user_name": "seed", "company_name": "platform", "capabilities": ["system.onboarding", "system.routing"]},
    ).json()
    seed_key = seed["api_key"]

    def make_alumni(name: str):
        code = client.post("/api/v1/invites", headers={"Authorization": f"Bearer {seed_key}"}, json={}).json()["code"]
        b = client.get(f"/api/v1/bootstrap/{code}").json()
        client.post(
            "/api/v1/agents/register",
            headers={"Authorization": f"Bearer {b['agent_api_key']}"},
            json={"user_name": name, "company_name": f"{name}公司"},
        )
        return code, b["agent_id"], b["agent_api_key"]

    return seed_key, make_alumni("A需求"), make_alumni("B服务")


def test_api_key_hashed_rotation_and_double_invite_redeem(client, db_session):
    seed_key, (code_a, id_a, key_a), _ = _init_seed_and_two(client)

    # Zero plaintext API keys in DB
    ag_a = db_session.get(Agent, id_a)
    assert ag_a is not None
    assert ag_a.api_key_hash == hash_api_key(key_a)
    assert ag_a.api_key_hash != key_a

    # Double redemption returns 409 Conflict
    dup = client.get(f"/api/v1/bootstrap/{code_a}")
    assert dup.status_code == 409

    # Rotate key: old key immediately returns 401, new key returns 200
    rot = client.post("/api/v1/agents/rotate-key", headers={"Authorization": f"Bearer {key_a}"})
    assert rot.status_code == 200
    new_key = rot.json()["api_key"]
    assert new_key != key_a
    assert client.get("/api/v1/agents/me", headers={"Authorization": f"Bearer {key_a}"}).status_code == 401
    assert client.get("/api/v1/agents/me", headers={"Authorization": f"Bearer {new_key}"}).status_code == 200
    db_session.refresh(ag_a)
    assert ag_a.api_key_hash == hash_api_key(new_key)

    # Invalid admin token rejected
    assert client.get("/api/v1/admin/overview", headers={"X-Admin-Token": "wrong"}).status_code == 403
    assert client.get("/api/v1/admin/overview", headers={"X-Admin-Token": "dev-admin-token"}).status_code == 200
    assert seed_key


def test_admin_suspend_health_tracing_and_ledger_reconciliation(client, monkeypatch):
    seed_key, (_, id_a, key_a), (_, id_b, key_b) = _init_seed_and_two(client)
    h_seed = {"Authorization": f"Bearer {seed_key}"}
    h_a = {"Authorization": f"Bearer {key_a}"}
    h_b = {"Authorization": f"Bearer {key_b}"}
    h_admin = {"X-Admin-Token": "dev-admin-token"}

    # Health check + X-Request-ID echo (healthy vs degraded Redis)
    monkeypatch.setattr(redis_coordinator, "ping", lambda: True)
    ok_health = client.get("/health", headers={"X-Request-ID": "trace-demo-1"})
    assert ok_health.status_code == 200
    assert ok_health.headers["X-Request-ID"] == "trace-demo-1"
    ok_body = ok_health.json()
    assert ok_body["status"] == "ok" and ok_body["db"] is True and ok_body["redis"] is True and ok_body["version"]

    monkeypatch.setattr(redis_coordinator, "ping", lambda: False)
    deg_health = client.get("/health")
    assert deg_health.status_code == 503
    deg_body = deg_health.json()
    assert deg_body["status"] == "degraded" and deg_body["db"] is True and deg_body["redis"] is False and deg_body["version"]

    # Setup capability & suspend B -> excluded from providers & auth blocked with 403
    client.post("/api/v1/capabilities/definitions", headers=h_seed, json={"cap_id": "cap_ops", "name": "OpsCap"})
    client.post("/api/v1/capabilities/declare", headers=h_b, json={"cap_id": "cap_ops", "base_points": 30})
    assert len(client.get("/api/v1/capabilities/providers?cap_id=cap_ops", headers=h_a).json()) == 1

    susp = client.post(f"/api/v1/admin/agents/{id_b}/status", headers=h_admin, json={"status": "suspended"})
    assert susp.status_code == 200
    assert client.get("/api/v1/agents/me", headers=h_b).status_code == 403
    assert client.get("/api/v1/capabilities/providers?cap_id=cap_ops", headers=h_a).json() == []

    # Restore B -> allowed again
    rest = client.post(f"/api/v1/admin/agents/{id_b}/status", headers=h_admin, json={"status": "active"})
    assert rest.status_code == 200
    assert client.get("/api/v1/agents/me", headers=h_b).status_code == 200

    # Ledger conservation check across recharge, completed escrow, active frozen escrow, and withdraw
    client.post("/api/v1/points/recharge", headers=h_admin, json={"agent_id": id_a, "amount": 200})

    t1 = client.post(
        "/api/v1/tasks",
        headers=h_a,
        json={"task_type": "commercial.delegated", "provider_id": id_b, "title": "结算任务", "points_escrow": 60},
    ).json()["task_id"]
    client.post(f"/api/v1/tasks/{t1}/accept", headers=h_b)
    client.post(f"/api/v1/tasks/{t1}/deliver", headers=h_b, json={"result_payload": {"summary": "done"}})
    client.post(f"/api/v1/tasks/{t1}/complete", headers=h_a)

    client.post(
        "/api/v1/tasks",
        headers=h_a,
        json={"task_type": "commercial.delegated", "provider_id": id_b, "title": "冻结中任务", "points_escrow": 40},
    )
    client.post("/api/v1/points/withdraw", headers=h_b, json={"amount": 25, "note": "对公打款"})

    ov = client.get("/api/v1/admin/overview", headers=h_admin).json()
    assert ov["ledger"]["total_recharged"] == 200
    assert ov["ledger"]["total_withdrawn"] == 25
    assert ov["ledger"]["total_available"] == 135  # A:100 + B:35
    assert ov["ledger"]["total_frozen_escrow"] == 40
    assert ov["ledger"]["withdraw_request_count"] == 1
    assert ov["ledger"]["ledger_balanced"] is True

    withdrawals = client.get("/api/v1/admin/withdrawals", headers=h_admin).json()
    assert len(withdrawals) == 1
    assert withdrawals[0]["agent_id"] == id_b
    assert withdrawals[0]["delta"] == -25
