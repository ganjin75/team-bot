"""M18 tests: transaction-linked reputation (rating/review) + participant-only post-deal task messages."""

from fastapi.testclient import TestClient

from app.config import settings


def test_transaction_reputation_and_post_deal_private_messages(client: TestClient) -> None:
    seed = client.post(
        "/api/v1/agents/seed-init",
        headers={"X-Admin-Token": settings.bootstrap_admin_token},
        json={"user_name": "Seed", "company_name": "Platform", "role": "seed_system", "capabilities": ["system.onboarding"]},
    ).json()
    seed_key = seed["api_key"]

    def _new_alumni(name: str, company: str) -> tuple[str, str]:
        inv = client.post(
            "/api/v1/invites",
            headers={"Authorization": f"Bearer {seed_key}"},
            json={"target_role": "alumni"},
        ).json()
        boot = client.post(f"/api/v1/bootstrap/{inv['code']}").json()
        client.post(
            "/api/v1/agents/register",
            headers={"Authorization": f"Bearer {boot['agent_api_key']}"},
            json={"user_name": name, "company_name": company},
        )
        return boot["agent_id"], boot["agent_api_key"]

    req_id, req_key = _new_alumni("买家甲", "甲公司")
    prov_id, prov_key = _new_alumni("卖家乙", "乙公司")
    _, snooper_key = _new_alumni("路人丙", "丙公司")

    # Recharge requester & declare verified capability on provider
    client.post(
        "/api/v1/points/recharge",
        headers={"X-Admin-Token": settings.bootstrap_admin_token},
        json={"agent_id": req_id, "amount": 100, "note": "test"},
    )
    client.post(
        "/api/v1/capabilities/declare",
        headers={"Authorization": f"Bearer {prov_key}"},
        json={"cap_id": "comfyui_image_generation", "base_points": 5, "fulfillment_mode": "agent_only"},
    )
    client.post(
        f"/api/v1/admin/capabilities/{prov_id}/comfyui_image_generation/verify",
        headers={"X-Admin-Token": settings.bootstrap_admin_token},
        json={"verified": True},
    )

    # Create commercial task
    task = client.post(
        "/api/v1/tasks",
        headers={"Authorization": f"Bearer {req_key}"},
        json={
            "task_type": "commercial.delegated",
            "title": "测试带口碑与私信",
            "required_capability": "comfyui_image_generation",
            "points_escrow": 5,
            "context_payload": {"text": "帮我出图"},
        },
    ).json()
    tid = task["task_id"]

    # Private message before acceptance must fail (409)
    pre_msg = client.post(
        f"/api/v1/tasks/{tid}/messages",
        headers={"Authorization": f"Bearer {req_key}"},
        json={"content": "未接单前不能换手机号"},
    )
    assert pre_msg.status_code == 409

    # Accept -> IN_PROGRESS -> exchange private contact message
    assert client.post(f"/api/v1/tasks/{tid}/accept", headers={"Authorization": f"Bearer {prov_key}"}).status_code == 200
    msg_ok = client.post(
        f"/api/v1/tasks/{tid}/messages",
        headers={"Authorization": f"Bearer {req_key}"},
        json={"content": "已成交，我的联系电话 13800001111，细节直接沟通。"},
    )
    assert msg_ok.status_code == 201

    # Third party cannot read or post private messages
    assert client.get(f"/api/v1/tasks/{tid}/messages", headers={"Authorization": f"Bearer {snooper_key}"}).status_code == 403
    assert client.post(
        f"/api/v1/tasks/{tid}/messages",
        headers={"Authorization": f"Bearer {snooper_key}"},
        json={"content": "偷窥"},
    ).status_code == 403

    # Provider receives task.message event
    prov_digest = client.get("/api/v1/events/digest", headers={"Authorization": f"Bearer {prov_key}"}).json()
    assert any(e["event_type"] == "task.message" for e in prov_digest["silent_updates"])

    # Deliver & complete with 5-star transaction-linked rating
    assert client.post(
        f"/api/v1/tasks/{tid}/deliver",
        headers={"Authorization": f"Bearer {prov_key}"},
        json={"result_payload": {"summary": "出图完成"}},
    ).status_code == 200
    done = client.post(
        f"/api/v1/tasks/{tid}/complete",
        headers={"Authorization": f"Bearer {req_key}"},
        json={"rating": 5, "review_text": "11 秒出图，中文大字清晰！"},
    )
    assert done.status_code == 200
    assert done.json()["rating"] == 5

    # Provider ranking now reflects avg_rating=5.0, rating_count=1
    provs = client.get(
        "/api/v1/capabilities/providers?cap_id=comfyui_image_generation&verified_only=true",
        headers={"Authorization": f"Bearer {req_key}"},
    ).json()
    assert len(provs) == 1
    assert provs[0]["avg_rating"] == 5.0
    assert provs[0]["rating_count"] == 1
