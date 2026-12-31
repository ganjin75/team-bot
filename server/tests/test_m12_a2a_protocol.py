from app.services import ledger


def test_a2a_agent_cards_input_required_and_revision_loop(client, db_session):
    seed = client.post(
        "/api/v1/agents/seed-init",
        headers={"X-Admin-Token": "dev-admin-token"},
        json={"user_name": "seed", "company_name": "platform", "capabilities": ["system.onboarding"]},
    ).json()
    h_seed = {"Authorization": f"Bearer {seed['api_key']}"}
    h_admin = {"X-Admin-Token": "dev-admin-token"}

    def make_alumni(name: str, company: str, caps: list[str]):
        inv = client.post("/api/v1/invites", headers=h_seed, json={}).json()["code"]
        b = client.get(f"/api/v1/bootstrap/{inv}").json()
        client.post(
            "/api/v1/agents/register",
            headers={"Authorization": f"Bearer {b['agent_api_key']}"},
            json={"user_name": name, "company_name": company, "region": "重庆", "industry_code": "L72", "capabilities": caps},
        )
        return b["agent_id"], b["agent_api_key"]

    id_a, key_a = make_alumni("张总", "星辰科技", [])
    id_b, key_b = make_alumni("林律师", "启明律所", ["contract_review"])
    _, key_c = make_alumni("旁观者", "路人甲公司", [])
    h_a = {"Authorization": f"Bearer {key_a}"}
    h_b = {"Authorization": f"Bearer {key_b}"}
    h_c = {"Authorization": f"Bearer {key_c}"}

    # 1. Platform well-known Agent Card
    plat_card = client.get("/.well-known/agent-card.json")
    assert plat_card.status_code == 200
    assert "INPUT_REQUIRED" in plat_card.json()["task_states"]
    assert plat_card.json()["privacy_policy"]["no_public_contact_fields"] is True

    # 2. Peer Agent Card (no secrets / no contact fields)
    peer_card = client.get(f"/api/v1/agents/{id_b}/card", headers=h_a)
    assert peer_card.status_code == 200
    assert peer_card.json()["privacy_policy"] == "no_public_contact"
    assert peer_card.json()["skills"][0]["id"] == "contract_review"
    assert "api_key" not in peer_card.json()

    # 3. Commercial task -> accept -> INPUT_REQUIRED (escrow stays frozen) -> reply resumes IN_PROGRESS
    client.post("/api/v1/points/recharge", headers=h_admin, json={"agent_id": id_a, "amount": 100})
    tid = client.post(
        "/api/v1/tasks",
        headers=h_a,
        json={"task_type": "commercial.delegated", "provider_id": id_b, "title": "合同审查", "points_escrow": 40},
    ).json()["task_id"]
    client.post(f"/api/v1/tasks/{tid}/accept", headers=h_b)

    ask = client.post(f"/api/v1/tasks/{tid}/request-input", headers=h_b, json={"question": "请补传第3页附件"})
    assert ask.status_code == 200
    assert ask.json()["status"] == "INPUT_REQUIRED"
    assert ask.json()["lease_expires_at"] is None
    assert ledger.get_frozen_escrow(db_session, id_a) == 40

    # Requester sees INPUT_REQUIRED task in poll
    assert any(t["task_id"] == tid for t in client.get("/api/v1/tasks/poll", headers=h_a).json())

    rep = client.post(
        f"/api/v1/tasks/{tid}/reply-input",
        headers=h_a,
        json={"message": "已补充第3页", "attachments": ["https://example.com/page3.pdf"]},
    )
    assert rep.status_code == 200
    assert rep.json()["status"] == "IN_PROGRESS"

    # 4. Deliver -> request-revision -> re-deliver -> complete
    client.post(f"/api/v1/tasks/{tid}/deliver", headers=h_b, json={"result_payload": {"summary": "初版"}})
    rev = client.post(f"/api/v1/tasks/{tid}/request-revision", headers=h_a, json={"reason": "补写第2条违约金测算"})
    assert rev.status_code == 200
    assert rev.json()["status"] == "IN_PROGRESS"
    assert rev.json()["auto_complete_at"] is None

    client.post(f"/api/v1/tasks/{tid}/deliver", headers=h_b, json={"result_payload": {"summary": "修订版"}})
    done = client.post(f"/api/v1/tasks/{tid}/complete", headers=h_a)
    assert done.status_code == 200
    assert ledger.get_available_balance(db_session, id_b) == 40

    # 5. Multi-turn messages scoped strictly to participants (third party gets 403)
    msgs = client.get(f"/api/v1/tasks/{tid}/messages", headers=h_a).json()
    assert [m["kind"] for m in msgs] == ["input_required", "input_provided", "revision_requested"]
    assert client.get(f"/api/v1/tasks/{tid}/messages", headers=h_c).status_code == 403
