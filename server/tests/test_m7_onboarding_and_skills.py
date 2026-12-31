from app.config import settings
from app.services import ledger


def test_bootstrap_manifest_starter_skills_and_welcome_points(client, db_session, monkeypatch):
    seed = client.post(
        "/api/v1/agents/seed-init",
        headers={"X-Admin-Token": "dev-admin-token"},
        json={"user_name": "seed", "company_name": "platform", "capabilities": ["system.onboarding"]},
    ).json()
    h_seed = {"Authorization": f"Bearer {seed['api_key']}"}
    h_admin = {"X-Admin-Token": "dev-admin-token"}

    # Default welcome points = 0; manifest still includes starter_skills & onboarding_prompts
    inv1 = client.post("/api/v1/invites", headers=h_seed, json={}).json()["code"]
    b1 = client.get(f"/api/v1/bootstrap/{inv1}").json()
    assert b1["welcome_points_granted"] == 0
    assert ledger.get_available_balance(db_session, b1["agent_id"]) == 0
    skill_ids = {s["skill_id"] for s in b1["starter_skills"]}
    assert {"alumni-platform", "onboard-interview", "first-task-guide", "skl_customer_brief", "skl_quote_compare"}.issubset(skill_ids)
    assert len(b1["onboarding_prompts"]) >= 2

    # When configured ONBOARDING_WELCOME_POINTS=30, new alumni gets 30 pts atomically
    monkeypatch.setattr(settings, "onboarding_welcome_points", 30)
    inv2 = client.post("/api/v1/invites", headers=h_seed, json={}).json()["code"]
    b2 = client.get(f"/api/v1/bootstrap/{inv2}").json()
    assert b2["welcome_points_granted"] == 30
    assert ledger.get_available_balance(db_session, b2["agent_id"]) == 30

    ov = client.get("/api/v1/admin/overview", headers=h_admin).json()
    assert ov["ledger"]["total_recharged"] == 30
    assert ov["ledger"]["ledger_balanced"] is True
