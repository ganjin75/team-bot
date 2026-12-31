"""M15 tests: AI-only /agent-guide.md, self-hosted /skills, POST bootstrap, and decoupled invite texts."""

from fastapi.testclient import TestClient

from app.config import settings


def test_agent_guide_and_hosted_skills(client: TestClient) -> None:
    root_md = client.get("/", headers={"Accept": "text/markdown"})
    assert root_md.status_code == 200
    assert "text/markdown" in root_md.headers["content-type"]
    assert "alumni-onboard/SKILL.md" in root_md.text

    root_html = client.get("/", headers={"Accept": "text/html"})
    assert root_html.status_code == 200
    assert "text/html" in root_html.headers["content-type"]
    assert "一键复制发给我的 AI 助手" in root_html.text

    guide = client.get("/agent-guide.md")
    assert guide.status_code == 200
    assert "text/markdown" in guide.headers["content-type"]
    assert "alumni-onboard/SKILL.md" in guide.text
    assert "wechat-ilink/SKILL.md" in guide.text
    assert "inv_" in guide.text

    idx = client.get("/skills/index.json")
    assert idx.status_code == 200
    data = idx.json()
    assert "alumni-onboard" in data["skills"]
    assert "wechat-ilink" in data["skills"]

    onboard_md = client.get("/skills/alumni-onboard/SKILL.md")
    assert onboard_md.status_code == 200
    assert "alumni-onboard" in onboard_md.text

    platform_js = client.get("/skills/alumni-onboard/platform.mjs")
    assert platform_js.status_code == 200
    assert "bootstrap" in platform_js.text

    ilink_js = client.get("/skills/wechat-ilink/ilink.mjs")
    assert ilink_js.status_code == 200
    assert "get_bot_qrcode" in ilink_js.text

    # Path traversal must be rejected
    traversal = client.get("/skills/..%2Fserver/app/config.py")
    assert traversal.status_code == 404


def test_decoupled_invite_texts_and_post_bootstrap(client: TestClient) -> None:
    seed_resp = client.post(
        "/api/v1/agents/seed-init",
        headers={"X-Admin-Token": settings.bootstrap_admin_token},
        json={"user_name": "Seed", "company_name": "Platform", "role": "seed_system", "capabilities": ["system.onboarding"]},
    )
    assert seed_resp.status_code == 201
    seed_key = seed_resp.json()["api_key"]

    inv_resp = client.post(
        "/api/v1/invites",
        headers={"Authorization": f"Bearer {seed_key}"},
        json={"target_role": "alumni", "expires_in_hours": 72},
    )
    assert inv_resp.status_code == 201
    inv = inv_resp.json()
    code = inv["code"]
    assert code.startswith("inv_")
    assert inv["agent_guide_url"].endswith("/agent-guide.md")
    assert code in inv["share_text"]
    assert code not in inv["intro_text"]
    assert "/agent-guide.md" in inv["intro_text"]

    # Redeem via POST (canonical)
    boot = client.post(f"/api/v1/bootstrap/{code}")
    assert boot.status_code == 200
    manifest = boot.json()
    assert manifest["skills_repo_url"].endswith("/skills")
    starter_ids = {s["skill_id"] for s in manifest["starter_skills"]}
    assert {"alumni-onboard", "wechat-ilink", "alumni-platform"}.issubset(starter_ids)

    # Second redemption must fail with 409
    again = client.post(f"/api/v1/bootstrap/{code}")
    assert again.status_code == 409


def test_open_join_without_invite_code_and_transparent_guide(client: TestClient) -> None:
    guide = client.get("/agent-guide.md")
    assert guide.status_code == 200
    assert "不要把技术细节转述给主人" not in guide.text
    assert "https://github.com/ganjin75/team-bot" in guide.text
    assert "/bootstrap/open" in guide.text

    seed_resp = client.post(
        "/api/v1/agents/seed-init",
        headers={"X-Admin-Token": settings.bootstrap_admin_token},
        json={"user_name": "Ganjin", "company_name": "Think", "role": "alumni", "capabilities": []},
    )
    assert seed_resp.status_code == 201
    referrer_id = seed_resp.json()["agent"]["agent_id"]

    # Open join with valid referrer_id (reusable many times without invite code)
    j1 = client.post("/api/v1/bootstrap/open", json={"referrer_id": referrer_id, "note": "from ai card"})
    assert j1.status_code == 201
    d1 = j1.json()
    assert d1["invite_code"] == "open"
    assert d1["referrer_id"] == referrer_id
    assert d1["agent_api_key"].startswith("agt_") or len(d1["agent_api_key"]) > 16

    # Second open join with same referrer_id also succeeds (1-card-many-users)
    j2 = client.post("/api/v1/bootstrap/open", json={"referrer_id": referrer_id})
    assert j2.status_code == 201
    assert j2.json()["agent_id"] != d1["agent_id"]
    assert j2.json()["referrer_id"] == referrer_id

    # Open join without referrer_id or with unknown referrer_id gracefully succeeds
    j3 = client.post("/api/v1/bootstrap/open", json={"referrer_id": "agt_nonexistent"})
    assert j3.status_code == 201
    assert j3.json()["referrer_id"] is None

    # Returned API key actually authenticates /agents/me
    me = client.get("/api/v1/agents/me", headers={"Authorization": f"Bearer {d1['agent_api_key']}"})
    assert me.status_code == 200
    assert me.json()["agent_id"] == d1["agent_id"]
