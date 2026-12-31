"""M16 tests: bidirectional alumni feedback channel + platform/skill versioning."""

from fastapi.testclient import TestClient

from app.config import settings
from app.redis_client import redis_coordinator


def test_version_and_skills_manifest_hashes(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(redis_coordinator, "ping", lambda: True)
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["version"] == settings.platform_version

    ver = client.get("/api/v1/version")
    assert ver.status_code == 200
    vdata = ver.json()
    assert vdata["platform_version"] == settings.platform_version
    assert len(vdata["skills_manifest_hash"]) == 12
    assert "alumni-onboard" in vdata["skill_versions"]
    assert "wechat-ilink" in vdata["skill_versions"]

    idx = client.get("/skills/index.json")
    assert idx.status_code == 200
    idata = idx.json()
    assert idata["skills_manifest_hash"] == vdata["skills_manifest_hash"]
    onboard_files = idata["skills"]["alumni-onboard"]
    assert all(len(f["sha256"]) == 12 and f["size"] > 0 for f in onboard_files)


def test_bidirectional_feedback_channel(client: TestClient) -> None:
    seed = client.post(
        "/api/v1/agents/seed-init",
        headers={"X-Admin-Token": settings.bootstrap_admin_token},
        json={"user_name": "Seed", "company_name": "Platform", "role": "seed_system", "capabilities": ["system.onboarding"]},
    ).json()
    seed_key = seed["api_key"]

    inv = client.post(
        "/api/v1/invites",
        headers={"Authorization": f"Bearer {seed_key}"},
        json={"target_role": "alumni"},
    ).json()
    boot = client.post(f"/api/v1/bootstrap/{inv['code']}").json()
    alumni_key = boot["agent_api_key"]
    assert all("skill_md_url" in s for s in boot["starter_skills"])

    # 1. Alumni agent submits feedback directly
    fb = client.post(
        "/api/v1/feedback",
        headers={"Authorization": f"Bearer {alumni_key}"},
        json={
            "category": "bug",
            "severity": "minor",
            "title": "测试直传反馈通路",
            "content": "无需主人中转，智能体直接回传问题。",
            "context_json": {"node_version": "v22.23.5"},
        },
    )
    assert fb.status_code == 201
    fb_id = fb.json()["feedback_id"]
    assert fb_id.startswith("fb_")

    # 2. Seed system receives feedback.received event
    seed_digest = client.get("/api/v1/events/digest", headers={"Authorization": f"Bearer {seed_key}"}).json()
    assert seed_digest["platform_version"] == settings.platform_version
    assert len(seed_digest["skills_manifest_hash"]) == 12
    assert any(e["event_type"] == "feedback.received" for e in seed_digest["silent_updates"])

    # 3. Admin lists & replies to feedback
    admin_list = client.get(
        "/api/v1/admin/feedback?status=open",
        headers={"X-Admin-Token": settings.bootstrap_admin_token},
    )
    assert admin_list.status_code == 200
    assert any(x["feedback_id"] == fb_id for x in admin_list.json())

    patched = client.patch(
        f"/api/v1/admin/feedback/{fb_id}",
        headers={"X-Admin-Token": settings.bootstrap_admin_token},
        json={"status": "resolved", "admin_reply": "已修复，请运行 platform.mjs update 获取新版技能。"},
    )
    assert patched.status_code == 200
    assert patched.json()["status"] == "resolved"

    # 4. Alumni agent sees reply both in /feedback/mine and /events/digest
    mine = client.get("/api/v1/feedback/mine", headers={"Authorization": f"Bearer {alumni_key}"}).json()
    assert mine[0]["admin_reply"].startswith("已修复")
    al_digest = client.get("/api/v1/events/digest", headers={"Authorization": f"Bearer {alumni_key}"}).json()
    assert any(e["event_type"] == "feedback.replied" for e in al_digest["silent_updates"])
