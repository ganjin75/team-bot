from fastapi.testclient import TestClient

from app.main import app
from seed_agent.adapters.mock import MockILinkAdapter
from seed_agent.peer_runtime import PeerAgentRuntime
from seed_agent.routing_worker import build_routing_result


def test_resource_moats_ranking_card_and_routing_rule(client):
    seed = client.post(
        "/api/v1/agents/seed-init",
        headers={"X-Admin-Token": "dev-admin-token"},
        json={"user_name": "seed", "company_name": "platform", "capabilities": ["system.onboarding"]},
    ).json()
    h_seed = {"Authorization": f"Bearer {seed['api_key']}"}

    def make_alumni(name: str, company: str, caps: list[str]):
        inv = client.post("/api/v1/invites", headers=h_seed, json={}).json()["code"]
        b = client.get(f"/api/v1/bootstrap/{inv}").json()
        client.post(
            "/api/v1/agents/register",
            headers={"Authorization": f"Bearer {b['agent_api_key']}"},
            json={"user_name": name, "company_name": company, "capabilities": caps},
        )
        return b["agent_id"], b["agent_api_key"]

    id_a, key_a = make_alumni("A", "需求方", [])
    id_generic, key_g = make_alumni("G", "同质节点", ["video_render"])
    id_moat, key_m = make_alumni("M", "GPU算力节点", ["video_render"])
    h_a = {"Authorization": f"Bearer {key_a}"}
    h_g = {"Authorization": f"Bearer {key_g}"}
    h_m = {"Authorization": f"Bearer {key_m}"}

    # Invalid moat rejected with 400
    bad = client.post(
        "/api/v1/capabilities/declare",
        headers=h_m,
        json={"cap_id": "video_render", "resource_moats": ["fake_moat"]},
    )
    assert bad.status_code == 400

    # Generic node cheaper (50) vs moat node (80) — both unverified, moat node outranks generic!
    client.post("/api/v1/capabilities/declare", headers=h_g, json={"cap_id": "video_render", "base_points": 50})
    client.post(
        "/api/v1/capabilities/declare",
        headers=h_m,
        json={
            "cap_id": "video_render",
            "base_points": 80,
            "resource_moats": ["compute_hardware", "licensed_apis"],
            "moat_note": "RTX + ComfyUI 本地节点",
        },
    )

    ranked = client.get("/api/v1/capabilities/providers?cap_id=video_render", headers=h_a).json()
    assert ranked[0]["agent_id"] == id_moat
    assert ranked[0]["resource_moats"] == ["compute_hardware", "licensed_apis"]
    assert ranked[1]["agent_id"] == id_generic

    # Agent Card exposes resource_moats and moat_note
    card = client.get(f"/api/v1/agents/{id_moat}/card", headers=h_a).json()
    assert card["skills"][0]["resource_moats"] == ["compute_hardware", "licensed_apis"]
    assert card["skills"][0]["moat_note"] == "RTX + ComfyUI 本地节点"

    # RoutingWorker scarcity rule: homogeneous contract review -> local_skill; lawyer review -> remote_delegated
    skills = [
        {
            "skill_id": "skl_contract_check",
            "name": "合同风险初筛技能",
            "description": "采购合同违约金条款本地初筛",
            "repo_url": "https://example.com/contract",
            "maintainer_verified": True,
        }
    ]
    alumni = [{"agent_id": id_moat, "user_name": "林律师", "company_name": "启明律所", "status": "active", "capabilities": ["contract_review"]}]

    r_generic = build_routing_result("采购合同初筛", "帮我初筛这份采购合同违约条款", requester_id=id_a, skills=skills, alumni=alumni)
    assert r_generic["recommended_mode"] == "local_skill"
    assert r_generic["required_moats"] == []

    r_moat = build_routing_result("请律师复核合同", "请律师复核并给出意见", requester_id=id_a, skills=skills, alumni=alumni)
    assert r_moat["recommended_mode"] == "remote_delegated"
    assert "owner_authority" in r_moat["required_moats"]


def test_events_digest_and_batch_peer_runtime(client):
    seed = client.post(
        "/api/v1/agents/seed-init",
        headers={"X-Admin-Token": "dev-admin-token"},
        json={"user_name": "seed", "company_name": "platform", "capabilities": ["system.onboarding"]},
    ).json()
    h_seed = {"Authorization": f"Bearer {seed['api_key']}"}

    def make_alumni(name: str):
        inv = client.post("/api/v1/invites", headers=h_seed, json={}).json()["code"]
        b = client.get(f"/api/v1/bootstrap/{inv}").json()
        client.post(
            "/api/v1/agents/register",
            headers={"Authorization": f"Bearer {b['agent_api_key']}"},
            json={"user_name": name, "company_name": f"{name}公司"},
        )
        return b["agent_id"], b["agent_api_key"]

    id_a, key_a = make_alumni("甲")
    id_b, key_b = make_alumni("乙")
    h_a = {"Authorization": f"Bearer {key_a}"}
    h_b = {"Authorization": f"Bearer {key_b}"}

    # Create 2 tasks to B -> B accepts 1 and asks input on it; delivers the other? Just stack multiple events for A
    t1 = client.post("/api/v1/tasks", headers=h_a, json={"task_type": "commercial.delegated", "provider_id": id_b, "title": "任务一"}).json()["task_id"]
    t2 = client.post("/api/v1/tasks", headers=h_a, json={"task_type": "commercial.delegated", "provider_id": id_b, "title": "任务二"}).json()["task_id"]
    client.post(f"/api/v1/tasks/{t1}/accept", headers=h_b)  # silent: task.accepted
    client.post(f"/api/v1/tasks/{t1}/request-input", headers=h_b, json={"question": "请补合同附件"})  # action: needs_owner_input
    client.post(f"/api/v1/tasks/{t2}/accept", headers=h_b)  # silent: task.accepted
    client.post(f"/api/v1/tasks/{t2}/deliver", headers=h_b, json={"result_payload": {"summary": "done"}})  # action: needs_owner_review

    dig = client.get("/api/v1/events/digest", headers=h_a).json()
    assert dig["total_unacked"] == 4
    assert dig["action_count"] == 2
    assert dig["silent_count"] == 2
    assert len(dig["needs_owner_input"]) == 1
    assert len(dig["needs_owner_review"]) == 1

    # PeerAgentRuntime.run_digest_once collapses all 4 events into ONE single WeChat message and acks all 4!
    ilink = MockILinkAdapter()
    tc = TestClient(app)
    tc.base_url = "http://testserver/api/v1"
    tc.headers.update(h_a)
    res = PeerAgentRuntime("http://testserver/api/v1", key_a, ilink_adapter=ilink, client=tc).run_digest_once()
    assert res == {"sent": 1, "acked": 4, "action_count": 2}
    assert len(ilink.sent_messages) == 1
    assert "今日待拍板清单（共 2 项）" in ilink.sent_messages[0]["message"]
    assert "另有 2 条过程动态已静默归档" in ilink.sent_messages[0]["message"]

    # Silent-only event produces 0 WeChat messages while still acking!
    t3 = client.post("/api/v1/tasks", headers=h_a, json={"task_type": "commercial.delegated", "provider_id": id_b, "title": "静默任务"}).json()["task_id"]
    client.post(f"/api/v1/tasks/{t3}/accept", headers=h_b)
    res2 = PeerAgentRuntime("http://testserver/api/v1", key_a, ilink_adapter=ilink, client=tc).run_digest_once()
    assert res2 == {"sent": 0, "acked": 1, "action_count": 0}
    assert len(ilink.sent_messages) == 1
