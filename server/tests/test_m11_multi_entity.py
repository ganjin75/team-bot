def test_multi_entity_search_and_no_public_contact_leak(client):
    seed = client.post(
        "/api/v1/agents/seed-init",
        headers={"X-Admin-Token": "dev-admin-token"},
        json={"user_name": "seed", "company_name": "platform", "capabilities": ["system.onboarding"]},
    ).json()
    h_seed = {"Authorization": f"Bearer {seed['api_key']}"}

    def bootstrap_one():
        inv = client.post("/api/v1/invites", headers=h_seed, json={}).json()["code"]
        b = client.get(f"/api/v1/bootstrap/{inv}").json()
        return b["agent_id"], b["agent_api_key"]

    id_boss, key_boss = bootstrap_one()
    _, key_peer = bootstrap_one()
    h_boss = {"Authorization": f"Bearer {key_boss}"}
    h_peer = {"Authorization": f"Bearer {key_peer}"}

    reg = client.post(
        "/api/v1/agents/register",
        headers=h_boss,
        json={
            "user_name": "尹崇国",
            "company_name": "学而行人工智能科技（重庆）有限公司",
            "region": "重庆",
            "industry_code": "M75",
            "capabilities": ["enterprise_ai_consulting", "weak_current_engineering"],
            "company_profile": {
                "company_name": "学而行人工智能科技（重庆）有限公司",
                "industry_tags": ["企业人工智能"],
                "main_business": "企业人工智能落地",
                "summary": "学而行人工智能科技",
                "affiliated_companies": [
                    {"company_name": "重庆海方科技有限公司", "focus": "弱电工程与智能化集成"}
                ],
            },
        },
    )
    assert reg.status_code == 200
    body = reg.json()
    for secret_field in ("phone", "mobile", "wechat_id", "api_key", "api_key_hash"):
        assert secret_field not in body

    # Search by affiliated company name ("海方") finds the node even when not in main_business!
    hit_name = client.get("/api/v1/agents/search?q=海方", headers=h_peer).json()
    assert hit_name["total"] == 1
    assert hit_name["items"][0]["agent_id"] == id_boss
    assert hit_name["items"][0]["affiliated_companies"][0]["company_name"] == "重庆海方科技有限公司"

    # Search by affiliated focus ("弱电") also hits
    hit_focus = client.get("/api/v1/agents/search?q=弱电", headers=h_peer).json()
    assert hit_focus["total"] == 1
    assert hit_focus["items"][0]["agent_id"] == id_boss
