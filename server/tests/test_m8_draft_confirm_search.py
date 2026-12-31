def test_draft_confirm_completeness_and_cross_field_search(client):
    seed = client.post(
        "/api/v1/agents/seed-init",
        headers={"X-Admin-Token": "dev-admin-token"},
        json={"user_name": "seed", "company_name": "platform", "capabilities": ["system.onboarding"]},
    ).json()
    h_seed = {"Authorization": f"Bearer {seed['api_key']}"}

    def bootstrap_one():
        code = client.post("/api/v1/invites", headers=h_seed, json={}).json()["code"]
        b = client.get(f"/api/v1/bootstrap/{code}").json()
        return b["agent_id"], b["agent_api_key"]

    id_a, key_a = bootstrap_one()
    id_b, key_b = bootstrap_one()
    h_a = {"Authorization": f"Bearer {key_a}"}
    h_b = {"Authorization": f"Bearer {key_b}"}

    # Freshly bootstrapped node is missing both minimal owner inputs (user_name + company_name)
    me0 = client.get("/api/v1/agents/me", headers=h_a).json()
    assert me0["profile_completeness"]["owner_input_complete"] is False
    assert set(me0["profile_completeness"]["missing_owner_inputs"]) == {"user_name", "company_name"}
    assert me0["profile_completeness"]["platform_enriched"] is False

    # Register peer B with name + company only (no industry_tags)
    client.post(
        "/api/v1/agents/register",
        headers=h_b,
        json={"user_name": "周总", "company_name": "精工机电有限公司", "capabilities": ["supply_chain_quote"]},
    )

    # Cross-field q= finds B by company name even though industry_tags is empty!
    hits = client.get("/api/v1/agents?role=alumni&q=机电", headers=h_a).json()
    assert [x["agent_id"] for x in hits] == [id_b]

    # Public alumni stats endpoint works without admin token
    stats = client.get("/api/v1/agents/stats", headers=h_a).json()
    assert stats["total_alumni"] == 2
    assert stats["online_alumni"] == 2
    assert stats["profiled_alumni"] == 0

    # Onboarding deliver holds draft -> confirm commits name + profile atomically
    t = client.post(
        "/api/v1/tasks",
        headers=h_a,
        json={"task_type": "system.onboarding", "title": "入驻", "context_payload": {"text": "重庆市思辨科技有限公司"}},
    ).json()
    client.post(f"/api/v1/tasks/{t['task_id']}/accept", headers=h_seed)
    client.post(
        f"/api/v1/tasks/{t['task_id']}/deliver",
        headers=h_seed,
        json={
            "result_payload": {
                "company_name": "重庆市思辨科技有限公司",
                "industry_tags": ["企业服务", "科技咨询"],
                "main_business": "数字化转型咨询与软件开发",
                "unified_social_credit_code": "91500000TEST0001",
                "summary": "科技咨询企业",
            }
        },
    )
    assert client.get("/api/v1/agents/me", headers=h_a).json()["company_name"] == ""

    comp = client.post(
        f"/api/v1/tasks/{t['task_id']}/complete",
        headers=h_a,
        json={"confirmed_profile": {"user_name": "冯哥", "capabilities": ["enterprise_ai_integration"]}},
    )
    assert comp.status_code == 200
    me_after = client.get("/api/v1/agents/me", headers=h_a).json()
    assert me_after["user_name"] == "冯哥"
    assert me_after["company_name"] == "重庆市思辨科技有限公司"
    assert me_after["profile_completeness"]["score"] == 100
    assert me_after["profile_completeness"]["owner_input_complete"] is True
    assert me_after["profile_completeness"]["platform_enriched"] is True

    stats_after = client.get("/api/v1/agents/stats", headers=h_a).json()
    assert stats_after["profiled_alumni"] == 1
    assert any(x["tag"] == "科技咨询" for x in stats_after["top_industries"])
