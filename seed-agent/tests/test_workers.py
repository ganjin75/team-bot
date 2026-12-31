"""End-to-end tests for OnboardingWorker, RoutingWorker, PeerAgentRuntime, and HttpILinkAdapter."""

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from seed_agent.adapters.http_adapters import HttpILinkAdapter
from seed_agent.adapters.mock import MockILinkAdapter
from seed_agent.onboarding_worker import (
    DEFAULT_PLAYBOOK,
    INDUSTRY_PLAYBOOKS,
    OnboardingWorker,
    build_first_task_menu,
    select_industry_playbook,
)
from seed_agent.peer_runtime import PeerAgentRuntime
from seed_agent.routing_worker import RoutingWorker


@pytest.fixture()
def env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    session = TestingSession()

    def _override():
        yield session

    app.dependency_overrides[get_db] = _override
    tc = TestClient(app)
    tc.base_url = "http://testserver/api/v1"
    try:
        yield tc
    finally:
        app.dependency_overrides.clear()
        session.close()
        Base.metadata.drop_all(bind=engine)


def _init_seed_and_alumni(tc: TestClient):
    seed = tc.post(
        "/agents/seed-init",
        headers={"X-Admin-Token": "dev-admin-token"},
        json={
            "user_name": "seed",
            "company_name": "平台",
            "capabilities": ["system.onboarding", "system.routing"],
        },
    ).json()
    seed_key = seed["api_key"]

    def make_alumni(name: str, company: str, caps: list[str] | None = None):
        code = tc.post("/invites", headers={"Authorization": f"Bearer {seed_key}"}, json={}).json()["code"]
        b = tc.get(f"/bootstrap/{code}").json()
        if caps is not None:
            tc.post(
                "/agents/register",
                headers={"Authorization": f"Bearer {b['agent_api_key']}"},
                json={"user_name": name, "company_name": company, "capabilities": caps},
            )
        return b["agent_id"], b["agent_api_key"]

    a_id, a_key = make_alumni("张总", "星辰制造", [])
    b_id, b_key = make_alumni("林律师", "启明律所", ["contract_review", "bidding_assist"])
    return seed_key, a_id, a_key, b_id, b_key


def test_onboarding_routing_and_peer_runtime(env: TestClient):
    seed_key, a_id, a_key, b_id, b_key = _init_seed_and_alumni(env)
    seed_headers = {"Authorization": f"Bearer {seed_key}"}
    a_headers = {"Authorization": f"Bearer {a_key}"}
    b_headers = {"Authorization": f"Bearer {b_key}"}

    # Publish verified open-source skill
    env.post(
        "/skills",
        headers=seed_headers,
        json={
            "skill_id": "skl_contract_check",
            "name": "合同风险初筛技能",
            "description": "采购合同违约金与知识产权条款本地初筛",
            "repo_url": "https://github.com/alumni-platform/skill-contract-check",
            "maintainer_verified": True,
        },
    )

    # 1. Onboarding recommends real registered alumni (林律师)
    t_onb = env.post(
        "/tasks",
        headers=a_headers,
        json={
            "task_type": "system.onboarding",
            "title": "新校友入驻",
            "context_payload": {"text": "星辰精密制造有限公司", "attachments": ["https://example.com/a.pdf"]},
        },
    ).json()
    ilink_seed = MockILinkAdapter()
    seed_client = TestClient(app)
    seed_client.base_url = "http://testserver/api/v1"
    seed_client.headers.update(seed_headers)
    assert OnboardingWorker("http://testserver/api/v1", seed_key, ilink_adapter=ilink_seed, client=seed_client).run_once() == 1

    # Draft MUST NOT overwrite public agent profile before owner confirmation
    me_before = env.get("/agents/me", headers=a_headers).json()
    assert me_before["company_name"] == "星辰制造"
    assert me_before["company_profile"] == {}

    # Owner confirms draft in one shot (with name confirmed)
    comp = env.post(
        f"/tasks/{t_onb['task_id']}/complete",
        headers=a_headers,
        json={"confirmed_profile": {"user_name": "张总"}},
    )
    assert comp.status_code == 200

    me_a = env.get("/agents/me", headers=a_headers).json()
    assert me_a["user_name"] == "张总"
    assert me_a["company_name"] == "星辰精密制造有限公司"
    profile_a = me_a["company_profile"]
    assert any(p["agent_id"] == b_id for p in profile_a["recommended_providers"])
    assert len(profile_a["ai_opportunities"]) == 3
    assert len(profile_a["first_task_menu"]) == 3
    assert profile_a["first_task_menu"][0]["mode"] == "local_skill"
    assert profile_a["first_task_menu"][0]["estimated_points"] == 0
    assert profile_a["playbook"] == "manufacturing"
    assert profile_a["evidence_items"][0]["grade"] == "E1"
    assert len(ilink_seed.sent_messages) == 1
    assert "回复 1" in ilink_seed.sent_messages[0]["message"]

    # 2. RoutingWorker recommends local_skill for confidential contract request
    t_route = env.post(
        "/tasks",
        headers=a_headers,
        json={
            "task_type": "system.routing",
            "title": "涉密采购合同初筛",
            "context_payload": {"text": "这份合同涉密不能外发"},
        },
    ).json()
    assert RoutingWorker("http://testserver/api/v1", seed_key, ilink_adapter=ilink_seed, client=seed_client).run_once() == 1
    routed = env.get(f"/tasks/{t_route['task_id']}", headers=a_headers).json()
    assert routed["status"] == "DELIVERED"
    assert routed["result_payload"]["recommended_mode"] == "local_skill"
    assert routed["result_payload"]["matched_skills"][0]["skill_id"] == "skl_contract_check"

    # 3. RoutingWorker recommends remote_delegated for resource intro / non-confidential review
    t_route2 = env.post(
        "/tasks",
        headers=a_headers,
        json={
            "task_type": "system.routing",
            "title": "找律师审采购合同",
            "context_payload": {"text": "已脱敏，请校友律师协同看看"},
        },
    ).json()
    assert RoutingWorker("http://testserver/api/v1", seed_key, ilink_adapter=ilink_seed, client=seed_client).run_once() == 1
    routed2 = env.get(f"/tasks/{t_route2['task_id']}", headers=a_headers).json()
    assert routed2["result_payload"]["recommended_mode"] == "remote_delegated"
    assert routed2["result_payload"]["matched_providers"][0]["agent_id"] == b_id

    # 4. PeerAgentRuntime delivers & acks events cleanly (idempotent second run = 0)
    ilink_a = MockILinkAdapter()
    a_client = TestClient(app)
    a_client.base_url = "http://testserver/api/v1"
    a_client.headers.update(a_headers)
    rt_a = PeerAgentRuntime("http://testserver/api/v1", a_key, ilink_adapter=ilink_a, client=a_client)
    handled = rt_a.run_once()
    assert handled >= 3
    draft_msgs = [m["message"] for m in ilink_a.sent_messages if "草稿已生成" in m["message"]]
    assert draft_msgs and "E1" in draft_msgs[0]
    onb_msgs = [m["message"] for m in ilink_a.sent_messages if "入驻建档完成" in m["message"]]
    assert onb_msgs
    assert "回复 1" in onb_msgs[0]
    assert "校友能力榜" in onb_msgs[0]
    assert rt_a.run_once() == 0

    # Verify provider heartbeat & task.assigned notification
    env.post(
        "/tasks",
        headers=a_headers,
        json={
            "task_type": "commercial.delegated",
            "provider_id": b_id,
            "fulfillment_mode": "human_agent_collab",
            "title": "合同初筛委托",
        },
    )
    ilink_b = MockILinkAdapter()
    b_client = TestClient(app)
    b_client.base_url = "http://testserver/api/v1"
    b_client.headers.update(b_headers)
    assert PeerAgentRuntime("http://testserver/api/v1", b_key, ilink_adapter=ilink_b, client=b_client).run_once() == 1
    assert "人机协同交付" in ilink_b.sent_messages[0]["message"]


def test_http_ilink_adapter_payload_and_headers(monkeypatch):
    captured = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["idem"] = request.headers.get("Idempotency-Key")
        captured["body"] = request.read().decode("utf-8")
        return httpx.Response(200, json={"ok": True, "messageIds": ["m1"]})

    orig_client = httpx.Client

    class FakeClient(orig_client):
        def __init__(self, *args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(_handler)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", FakeClient)
    adapter = HttpILinkAdapter("http://ilink.local/internal/reports", token="secret-tok")
    res = adapter.send_text("agt_9", "你好", idempotency_key="evt_9")
    assert res["ok"] is True
    assert captured["url"] == "http://ilink.local/internal/reports"
    assert captured["auth"] == "Bearer secret-tok"
    assert captured["idem"] == "evt_9"
    assert "你好" in captured["body"]


def test_playbook_weighted_scoring_and_deduped_menu():
    key, _ = select_industry_playbook(
        ["企业服务", "科技咨询"],
        "数字化转型咨询、软件开发及供应链协同服务。",
        company_name="重庆市思辨科技有限公司",
    )
    assert key == "software"

    for _, _, playbook in INDUSTRY_PLAYBOOKS:
        menu = build_first_task_menu(playbook, [])
        assert len(menu) == 3
        assert menu[0]["skill_id"] != menu[1]["skill_id"]

    default_menu = build_first_task_menu(DEFAULT_PLAYBOOK, [])
    assert len(default_menu) == 3
    assert default_menu[0]["skill_id"] != default_menu[1]["skill_id"]
