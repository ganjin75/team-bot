from datetime import timedelta

from app.models import Agent, TaskStatus, utcnow
from app.services import ledger, tasks as task_service


def _init_seed_and_three(client):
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
        return b["agent_id"], b["agent_api_key"]

    return seed_key, make_alumni("A需求"), make_alumni("B服务"), make_alumni("C替补")


def test_capability_probe_verification_and_auto_dispatch_redispatch(client, db_session):
    seed_key, (id_a, key_a), (id_b, key_b), (id_c, key_c) = _init_seed_and_three(client)
    h_seed = {"Authorization": f"Bearer {seed_key}"}
    h_a = {"Authorization": f"Bearer {key_a}"}
    h_b = {"Authorization": f"Bearer {key_b}"}
    h_c = {"Authorization": f"Bearer {key_c}"}

    # 1. Non-seed cannot define capability
    assert client.post(
        "/api/v1/capabilities/definitions",
        headers=h_a,
        json={"cap_id": "video_gen", "name": "视频生成"},
    ).status_code == 403

    # 2. Seed defines standard capability
    defn = client.post(
        "/api/v1/capabilities/definitions",
        headers=h_seed,
        json={
            "cap_id": "video_gen",
            "name": "AI 视频制作",
            "result_schema_id": "generic_deliverable_v1",
            "default_fulfillment_mode": "agent_only",
            "probe_prompt": "返回5秒视频拨测样片信息",
        },
    )
    assert defn.status_code == 201

    # 3. B & C declare capability (start unverified); C cheaper than B
    client.post("/api/v1/capabilities/declare", headers=h_b, json={"cap_id": "video_gen", "base_points": 80})
    client.post("/api/v1/capabilities/declare", headers=h_c, json={"cap_id": "video_gen", "base_points": 50})

    # 4. B runs system.probe -> delivers valid payload -> status becomes probe_passed
    probe = client.post("/api/v1/capabilities/video_gen/probe", headers=h_b)
    assert probe.status_code == 201
    pt_id = probe.json()["task_id"]
    client.post(f"/api/v1/tasks/{pt_id}/accept", headers=h_b)
    probe_done = client.post(
        f"/api/v1/tasks/{pt_id}/deliver",
        headers=h_b,
        json={"result_payload": {"summary": "probe video ok"}},
    )
    assert probe_done.status_code == 200
    assert probe_done.json()["status"] == "COMPLETED"

    # B is probe_passed -> outranks unverified C!
    providers = client.get("/api/v1/capabilities/providers?cap_id=video_gen", headers=h_a).json()
    assert providers[0]["agent_id"] == id_b
    assert providers[0]["verification_status"] == "probe_passed"
    assert providers[1]["agent_id"] == id_c
    assert providers[1]["verification_status"] == "unverified"

    # 5. Seed upgrades B to maintainer_verified
    v = client.post(
        f"/api/v1/capabilities/{id_b}/video_gen/verify",
        headers=h_seed,
        json={"verified": True},
    )
    assert v.status_code == 200
    assert v.json()["verification_status"] == "maintainer_verified"

    # 6. Auto-dispatch selects B without specifying provider_id!
    client.post(
        "/api/v1/points/recharge",
        headers={"X-Admin-Token": "dev-admin-token"},
        json={"agent_id": id_a, "amount": 200},
    )
    t = client.post(
        "/api/v1/tasks",
        headers=h_a,
        json={
            "task_type": "commercial.delegated",
            "required_capability": "video_gen",
            "title": "自动派单视频任务",
            "points_escrow": 60,
        },
    )
    assert t.status_code == 201
    tid = t.json()["task_id"]
    assert t.json()["provider_id"] == id_b
    assert t.json()["attempted_provider_ids"] == [id_b]

    # 7. B rejects -> automatically re-dispatches to C (escrow stays frozen!)
    rej = client.post(f"/api/v1/tasks/{tid}/reject", headers=h_b, json={"reason": "GPU忙"})
    assert rej.status_code == 200
    assert rej.json()["status"] == "PENDING_ACCEPT"
    assert rej.json()["provider_id"] == id_c
    assert rej.json()["attempted_provider_ids"] == [id_b, id_c]
    assert ledger.get_available_balance(db_session, id_a) == 140

    # 8. C accepts, delivers, A completes -> C gets 60 pts and reputation updated
    client.post(f"/api/v1/tasks/{tid}/accept", headers=h_c)
    client.post(
        f"/api/v1/tasks/{tid}/deliver",
        headers=h_c,
        json={"result_payload": {"summary": "成片交付"}},
    )
    client.post(f"/api/v1/tasks/{tid}/complete", headers=h_a)

    after = {p["agent_id"]: p for p in client.get("/api/v1/capabilities/providers?cap_id=video_gen", headers=h_a).json()}
    assert after[id_b]["rejected_count"] == 1
    assert after[id_c]["completed_count"] == 1
    assert ledger.get_available_balance(db_session, id_c) == 60


def test_lease_expiry_redispatches_and_offline_node_excluded(client, db_session):
    seed_key, (id_a, key_a), (id_b, key_b), (id_c, key_c) = _init_seed_and_three(client)
    h_seed = {"Authorization": f"Bearer {seed_key}"}
    h_a = {"Authorization": f"Bearer {key_a}"}
    h_b = {"Authorization": f"Bearer {key_b}"}
    h_c = {"Authorization": f"Bearer {key_c}"}

    client.post("/api/v1/capabilities/definitions", headers=h_seed, json={"cap_id": "cap_x", "name": "CapX"})
    client.post("/api/v1/capabilities/declare", headers=h_b, json={"cap_id": "cap_x", "base_points": 20})
    client.post("/api/v1/capabilities/declare", headers=h_c, json={"cap_id": "cap_x", "base_points": 30})
    client.post(f"/api/v1/capabilities/{id_b}/cap_x/verify", headers=h_seed, json={"verified": True})
    client.post("/api/v1/points/recharge", headers={"X-Admin-Token": "dev-admin-token"}, json={"agent_id": id_a, "amount": 100})

    # Stale heartbeat excludes B from online auto-dispatch
    ag_b = db_session.get(Agent, id_b)
    ag_b.last_heartbeat_at = utcnow() - timedelta(hours=2)
    db_session.commit()

    t1 = client.post(
        "/api/v1/tasks",
        headers=h_a,
        json={
            "task_type": "commercial.delegated",
            "required_capability": "cap_x",
            "title": "在线过滤",
            "points_escrow": 25,
            "lease_seconds": 14400,
        },
    ).json()
    assert t1["provider_id"] == id_c

    # Bring B back online; create a task that goes to B, then simulate PENDING_ACCEPT lease expiry -> re-dispatch to C
    client.post("/api/v1/agents/heartbeat", headers=h_b, json={"status": "active"})
    t2 = client.post(
        "/api/v1/tasks",
        headers=h_a,
        json={"task_type": "commercial.delegated", "required_capability": "cap_x", "title": "超时改派", "points_escrow": 25, "lease_seconds": 10},
    ).json()
    assert t2["provider_id"] == id_b

    # Simulate expiry of B's lease -> re-dispatches to C!
    task_service.expire_stale_leases(db_session, now=utcnow() + timedelta(seconds=30))
    after_t2 = client.get(f"/api/v1/tasks/{t2['task_id']}", headers=h_a).json()
    assert after_t2["status"] == TaskStatus.PENDING_ACCEPT.value
    assert after_t2["provider_id"] == id_c
    assert after_t2["attempted_provider_ids"] == [id_b, id_c]

    # Simulate expiry of C's lease too -> pool exhausted -> EXPIRED + refund!
    task_service.expire_stale_leases(db_session, now=utcnow() + timedelta(hours=2))
    final_t2 = client.get(f"/api/v1/tasks/{t2['task_id']}", headers=h_a).json()
    assert final_t2["status"] == TaskStatus.EXPIRED.value
    assert ledger.get_available_balance(db_session, id_a) == 75  # only t1 (25) still frozen
