from app.services import ledger


def test_cnp_bounty_double_opt_in_privacy_and_award(client, db_session):
    seed = client.post(
        "/api/v1/agents/seed-init",
        headers={"X-Admin-Token": "dev-admin-token"},
        json={"user_name": "seed", "company_name": "platform", "capabilities": ["system.onboarding"]},
    ).json()
    h_seed = {"Authorization": f"Bearer {seed['api_key']}"}
    h_admin = {"X-Admin-Token": "dev-admin-token"}

    def make_alumni(name: str, region: str):
        inv = client.post("/api/v1/invites", headers=h_seed, json={}).json()["code"]
        b = client.get(f"/api/v1/bootstrap/{inv}").json()
        client.post(
            "/api/v1/agents/register",
            headers={"Authorization": f"Bearer {b['agent_api_key']}"},
            json={"user_name": name, "company_name": f"{name}公司", "region": region},
        )
        return b["agent_id"], b["agent_api_key"]

    id_req, key_req = make_alumni("需求方", "重庆")
    id_p1, key_p1 = make_alumni("候选甲", "重庆")
    id_p2, key_p2 = make_alumni("候选乙", "重庆")
    _, key_stranger = make_alumni("路人丙", "上海")
    h_req = {"Authorization": f"Bearer {key_req}"}
    h_p1 = {"Authorization": f"Bearer {key_p1}"}
    h_p2 = {"Authorization": f"Bearer {key_p2}"}
    h_s = {"Authorization": f"Bearer {key_stranger}"}

    # Solvency gate prevents posting a paid bounty with zero points
    poor = client.post(
        "/api/v1/bounties",
        headers=h_req,
        json={"title": "智慧交通业务交流引荐", "region": "重庆", "reward_points": 50},
    )
    assert poor.status_code == 402

    client.post("/api/v1/points/recharge", headers=h_admin, json={"agent_id": id_req, "amount": 100})

    # Post anonymous CFP with max_proposals=2
    bnt = client.post(
        "/api/v1/bounties",
        headers=h_req,
        json={
            "title": "重庆智慧交通试点业务引荐",
            "description": "寻求合规业务交流与行业协会通道引荐",
            "acceptance_criteria": "中间人实名同意并完成有效转达",
            "region": "重庆",
            "required_capability": "resource_intro",
            "required_moats": ["owner_authority"],
            "fulfillment_mode": "human_only",
            "reward_points": 50,
            "max_proposals": 2,
            "anonymous": True,
        },
    )
    assert bnt.status_code == 201
    bid = bnt.json()["bounty_id"]

    # Peer sees anonymous requester_id masked
    board = client.get("/api/v1/bounties?region=重庆&moat=owner_authority", headers=h_p1).json()
    assert len(board) == 1
    assert board[0]["requester_id"] == "anonymous"

    # Self-bid rejected
    assert client.post(f"/api/v1/bounties/{bid}/proposals", headers=h_req, json={"pitch": "self"}).status_code == 400

    # P1 & P2 submit private proposals; duplicate/limit hit 409
    pr1 = client.post(f"/api/v1/bounties/{bid}/proposals", headers=h_p1, json={"pitch": "熟悉交委科技口协会", "proposed_points": 40})
    assert pr1.status_code == 201
    pr1_id = pr1.json()["proposal_id"]
    assert client.post(f"/api/v1/bounties/{bid}/proposals", headers=h_p1, json={"pitch": "dup"}).status_code == 409

    pr2 = client.post(f"/api/v1/bounties/{bid}/proposals", headers=h_p2, json={"pitch": "可引荐同行专家", "proposed_points": 50})
    assert pr2.status_code == 201
    pr2_id = pr2.json()["proposal_id"]

    # max_proposals=2 reached -> stranger blocked with 409
    assert client.post(f"/api/v1/bounties/{bid}/proposals", headers=h_s, json={"pitch": "late"}).status_code == 409

    # Privacy: P1 sees only self; stranger gets 403; requester sees both
    assert len(client.get(f"/api/v1/bounties/{bid}/proposals", headers=h_p1).json()) == 1
    assert client.get(f"/api/v1/bounties/{bid}/proposals", headers=h_s).status_code == 403
    assert len(client.get(f"/api/v1/bounties/{bid}/proposals", headers=h_req).json()) == 2

    # Digest surfaces both proposals under needs_bounty_selection
    dig = client.get("/api/v1/events/digest", headers=h_req).json()
    assert len(dig["needs_bounty_selection"]) == 2

    # Award P1 -> creates real commercial.delegated task, freezes 40 pts, rejects P2, ledger stays balanced!
    aw = client.post(f"/api/v1/bounties/{bid}/award/{pr1_id}", headers=h_req)
    assert aw.status_code == 200
    data = aw.json()
    assert data["bounty"]["status"] == "AWARDED"
    assert data["task"]["provider_id"] == id_p1
    assert data["task"]["points_escrow"] == 40
    assert ledger.get_available_balance(db_session, id_req) == 60
    assert ledger.get_frozen_escrow(db_session, id_req) == 40

    # Confirm P2 proposal marked REJECTED and ledger conserved
    p2_list = client.get(f"/api/v1/bounties/{bid}/proposals", headers=h_p2).json()
    assert p2_list[0]["status"] == "REJECTED"
    assert client.get("/api/v1/admin/overview", headers=h_admin).json()["ledger"]["ledger_balanced"] is True
    assert pr2_id
