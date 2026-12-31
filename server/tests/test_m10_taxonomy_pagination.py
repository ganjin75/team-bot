def test_taxonomy_alias_expansion_pagination_and_summary(client):
    seed = client.post(
        "/api/v1/agents/seed-init",
        headers={"X-Admin-Token": "dev-admin-token"},
        json={"user_name": "seed", "company_name": "platform", "capabilities": ["system.onboarding"]},
    ).json()
    h_seed = {"Authorization": f"Bearer {seed['api_key']}"}

    def add_alumni(name: str, company: str, region: str, code: str, caps: list[str]):
        inv = client.post("/api/v1/invites", headers=h_seed, json={}).json()["code"]
        b = client.get(f"/api/v1/bootstrap/{inv}").json()
        client.post(
            "/api/v1/agents/register",
            headers={"Authorization": f"Bearer {b['agent_api_key']}"},
            json={"user_name": name, "company_name": company, "region": region, "industry_code": code, "capabilities": caps},
        )
        return b["agent_id"], b["agent_api_key"]

    id1, key1 = add_alumni("干劲", "重庆市思辨科技有限公司", "重庆", "M75", ["business_intelligence", "enterprise_ai_consulting"])
    id2, _ = add_alumni("周总", "华东精工制造有限公司", "苏州", "C34", ["supply_chain_quote"])
    add_alumni("林律师", "启明律所", "上海", "L72", ["contract_review"])
    h1 = {"Authorization": f"Bearer {key1}"}

    # Taxonomy endpoint lists canonical industry codes and aliases
    tax = client.get("/api/v1/agents/taxonomy", headers=h1).json()
    assert any(x["code"] == "C34" for x in tax["industry_codes"])
    assert "机电" in tax["capability_aliases"]["supply_chain_quote"]

    # Alias expansion: searching "机电" matches Zhou's supply_chain_quote node!
    srch = client.get("/api/v1/agents/search?q=机电&summary_only=true", headers=h1).json()
    assert srch["total"] == 1
    assert srch["items"][0]["agent_id"] == id2
    assert "supply_chain_quote" in srch["expanded_terms"]
    assert "company_profile" not in srch["items"][0]  # compact summary protects agent context

    # Dimension filtering by region + industry_code
    cq = client.get("/api/v1/agents/search?region=重庆&industry_code=M75", headers=h1).json()
    assert cq["total"] == 1
    assert cq["items"][0]["agent_id"] == id1

    # Pagination limit/offset + X-Total-Count header on GET /agents
    page = client.get("/api/v1/agents?role=alumni&limit=2&offset=0", headers=h1)
    assert page.status_code == 200
    assert page.headers["X-Total-Count"] == "3"
    assert len(page.json()) == 2
