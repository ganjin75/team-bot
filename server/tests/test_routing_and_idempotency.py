def _setup(client):
    seed = client.post(
        "/api/v1/agents/seed-init",
        headers={"X-Admin-Token": "dev-admin-token"},
        json={
            "user_name": "seed",
            "company_name": "platform",
            "capabilities": ["system.onboarding", "system.routing"],
        },
    ).json()
    seed_id, seed_key = seed["agent"]["agent_id"], seed["api_key"]
    inv = client.post("/api/v1/invites", headers={"Authorization": f"Bearer {seed_key}"}, json={}).json()["code"]
    boot = client.get(f"/api/v1/bootstrap/{inv}").json()
    return seed_id, seed_key, boot["agent_id"], boot["agent_api_key"]


def test_system_routing_schema_and_task_list(client):
    seed_id, seed_key, req_id, req_key = _setup(client)
    t = client.post(
        "/api/v1/tasks",
        headers={"Authorization": f"Bearer {req_key}"},
        json={
            "task_type": "system.routing",
            "title": "帮我找人看涉密采购合同",
            "context_payload": {"text": "合同涉密，先看看有没有本地技能"},
        },
    )
    assert t.status_code == 201
    assert t.json()["provider_id"] == seed_id
    assert t.json()["result_schema_id"] == "routing_v1"
    tid = t.json()["task_id"]

    # Invalid routing deliverable rejected
    bad = client.post(
        f"/api/v1/tasks/{tid}/deliver",
        headers={"Authorization": f"Bearer {seed_key}"},
        json={"result_payload": {"intent_summary": "missing fields"}},
    )
    assert bad.status_code == 422

    # Valid routing deliverable succeeds
    ok = client.post(
        f"/api/v1/tasks/{tid}/deliver",
        headers={"Authorization": f"Bearer {seed_key}"},
        json={
            "result_payload": {
                "intent_summary": "合同风险初筛（涉密）",
                "recommended_mode": "local_skill",
                "suggested_fulfillment_mode": "agent_only",
                "matched_skills": [{"skill_id": "skl_contract_check"}],
                "matched_providers": [],
                "privacy_notice": "涉密内容建议拉取开源技能在本地运行",
            }
        },
    )
    assert ok.status_code == 200
    assert ok.json()["status"] == "DELIVERED"

    # Task list filtering works
    listed = client.get("/api/v1/tasks?role=requester&status=DELIVERED", headers={"Authorization": f"Bearer {req_key}"})
    assert listed.status_code == 200
    assert [x["task_id"] for x in listed.json()] == [tid]


def test_idempotency_prevents_duplicate_recharge_and_task(client):
    _, _, req_id, req_key = _setup(client)

    r1 = client.post(
        "/api/v1/points/recharge",
        headers={"X-Admin-Token": "dev-admin-token", "Idempotency-Key": "rch-1"},
        json={"agent_id": req_id, "amount": 100},
    )
    r2 = client.post(
        "/api/v1/points/recharge",
        headers={"X-Admin-Token": "dev-admin-token", "Idempotency-Key": "rch-1"},
        json={"agent_id": req_id, "amount": 100},
    )
    assert r1.status_code == 200 and r2.status_code == 200
    assert r2.json()["available_balance"] == 100

    t1 = client.post(
        "/api/v1/tasks",
        headers={"Authorization": f"Bearer {req_key}", "Idempotency-Key": "tsk-1"},
        json={"task_type": "system.routing", "title": "dup test"},
    )
    t2 = client.post(
        "/api/v1/tasks",
        headers={"Authorization": f"Bearer {req_key}", "Idempotency-Key": "tsk-1"},
        json={"task_type": "system.routing", "title": "dup test"},
    )
    assert t1.status_code == 201 and t2.status_code == 201
    assert t1.json()["task_id"] == t2.json()["task_id"]
