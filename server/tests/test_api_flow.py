from fastapi.testclient import TestClient

from app.config import settings


def _auth(api_key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {api_key}"}


def test_end_to_end_api_flow(client: TestClient) -> None:
    admin_headers = {"X-Admin-Token": settings.bootstrap_admin_token}

    # 1. Init seed onboarding agent
    seed_resp = client.post(
        "/api/v1/agents/seed-init",
        headers=admin_headers,
        json={
            "user_name": "入驻接待种子",
            "company_name": "校友会平台",
            "role": "seed_system",
            "capabilities": ["system.onboarding"],
        },
    )
    assert seed_resp.status_code == 201, seed_resp.text
    seed_key = seed_resp.json()["api_key"]
    seed_id = seed_resp.json()["agent"]["agent_id"]

    # 2. Seed agent creates peer alumni invites (all local Harness, symmetric role)
    inv_a = client.post(
        "/api/v1/invites",
        headers=_auth(seed_key),
        json={},
    )
    assert inv_a.status_code == 201
    demand_code = inv_a.json()["code"]

    inv_b = client.post(
        "/api/v1/invites",
        headers=_auth(seed_key),
        json={},
    )
    assert inv_b.status_code == 201
    provider_code = inv_b.json()["code"]

    # 3. Bootstrap both agents
    boot_demand = client.get(f"/api/v1/bootstrap/{demand_code}")
    assert boot_demand.status_code == 200
    demand_id = boot_demand.json()["agent_id"]
    demand_key = boot_demand.json()["agent_api_key"]
    assert boot_demand.json()["referrer_id"] == seed_id

    # Redeeming the same invite twice is rejected
    assert client.get(f"/api/v1/bootstrap/{demand_code}").status_code == 409

    boot_provider = client.get(f"/api/v1/bootstrap/{provider_code}")
    assert boot_provider.status_code == 200
    provider_id = boot_provider.json()["agent_id"]
    provider_key = boot_provider.json()["agent_api_key"]

    # Register alumni B capabilities (peer alumni can both request and fulfill)
    reg_provider = client.post(
        "/api/v1/agents/register",
        headers=_auth(provider_key),
        json={
            "user_name": "林律师",
            "company_name": "启明律所",
            "capabilities": ["contract_review", "resource_intro"],
        },
    )
    assert reg_provider.status_code == 200
    assert reg_provider.json()["role"] == "alumni"

    # 4. Demand agent triggers system.onboarding kickoff
    onboard_task = client.post(
        "/api/v1/tasks",
        headers=_auth(demand_key),
        json={
            "task_type": "system.onboarding",
            "title": "企业入驻建档",
            "context_payload": {"text": "星辰精密制造有限公司"},
        },
    )
    assert onboard_task.status_code == 201
    onboard_id = onboard_task.json()["task_id"]
    assert onboard_task.json()["provider_id"] == seed_id

    # Seed polls, accepts, delivers structured profile, completes
    polled = client.get("/api/v1/tasks/poll", headers=_auth(seed_key))
    assert any(t["task_id"] == onboard_id for t in polled.json())
    assert client.post(f"/api/v1/tasks/{onboard_id}/accept", headers=_auth(seed_key)).status_code == 200
    deliver = client.post(
        f"/api/v1/tasks/{onboard_id}/deliver",
        headers=_auth(seed_key),
        json={
            "result_payload": {
                "company_name": "星辰精密制造有限公司",
                "industry_tags": ["精密制造"],
                "main_business": "精密模具与自动化零件",
                "summary": "校友制造企业",
            }
        },
    )
    assert deliver.status_code == 200
    assert client.post(f"/api/v1/tasks/{onboard_id}/complete", headers=_auth(demand_key)).status_code == 200

    me_demand = client.get("/api/v1/agents/me", headers=_auth(demand_key))
    assert me_demand.json()["company_name"] == "星辰精密制造有限公司"

    # 5. Offline recharge + Commercial delegated task
    recharge = client.post(
        "/api/v1/points/recharge",
        headers=admin_headers,
        json={"agent_id": demand_id, "amount": 200, "note": "企业会员年包"},
    )
    assert recharge.status_code == 200
    assert recharge.json()["available_balance"] == 200

    comm_task = client.post(
        "/api/v1/tasks",
        headers=_auth(demand_key),
        json={
            "task_type": "commercial.delegated",
            "fulfillment_mode": "human_agent_collab",
            "provider_id": provider_id,
            "title": "采购合同风险初筛",
            "context_payload": {"text": "请审核附件合同条款", "attachments": ["https://oss.example/contract.pdf"]},
            "points_escrow": 50,
        },
    )
    assert comm_task.status_code == 201
    assert comm_task.json()["fulfillment_mode"] == "human_agent_collab"
    comm_id = comm_task.json()["task_id"]

    assert client.post(f"/api/v1/tasks/{comm_id}/accept", headers=_auth(provider_key)).status_code == 200
    assert (
        client.post(
            f"/api/v1/tasks/{comm_id}/deliver",
            headers=_auth(provider_key),
            json={"result_payload": {"summary": "发现2处付款与违约风险", "reviewer_confirmed": True}},
        ).status_code
        == 200
    )
    assert client.post(f"/api/v1/tasks/{comm_id}/complete", headers=_auth(demand_key)).status_code == 200

    assert client.get("/api/v1/points/balance", headers=_auth(demand_key)).json()["available_balance"] == 150
    assert client.get("/api/v1/points/balance", headers=_auth(provider_key)).json()["available_balance"] == 50

    # 6. Open-source skill registry
    pub = client.post(
        "/api/v1/skills",
        headers=_auth(seed_key),
        json={
            "skill_id": "skl_contract_check",
            "name": "合同风险初筛技能",
            "description": "开源技能，支持本地运行",
            "repo_url": "https://github.com/alumni-platform/skill-contract-check",
            "maintainer_verified": True,
        },
    )
    assert pub.status_code == 201
    listed = client.get("/api/v1/skills", params={"q": "合同"})
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert listed.json()[0]["skill_id"] == "skl_contract_check"
