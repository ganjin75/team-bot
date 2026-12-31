from datetime import timedelta

from app.config import settings
from app.models import utcnow
from app.services.files import cleanup_expired_files


def _seed(client):
    r = client.post(
        "/api/v1/agents/seed-init",
        headers={"X-Admin-Token": "dev-admin-token"},
        json={"user_name": "seed", "company_name": "platform", "capabilities": ["system.onboarding", "system.routing"]},
    )
    assert r.status_code == 201
    data = r.json()
    return data["agent"]["agent_id"], data["api_key"]


def _bootstrap_alumni(client, seed_key: str):
    inv = client.post("/api/v1/invites", headers={"Authorization": f"Bearer {seed_key}"}, json={})
    assert inv.status_code == 201
    code = inv.json()["code"]
    boot = client.get(f"/api/v1/bootstrap/{code}")
    assert boot.status_code == 200
    m = boot.json()
    return m["agent_id"], m["agent_api_key"]


def test_event_inbox_lifecycle_and_ack(client):
    seed_id, seed_key = _seed(client)
    req_id, req_key = _bootstrap_alumni(client, seed_key)
    prov_id, prov_key = _bootstrap_alumni(client, seed_key)

    r = client.post(
        "/api/v1/tasks",
        headers={"Authorization": f"Bearer {req_key}"},
        json={"task_type": "commercial.delegated", "provider_id": prov_id, "title": "合同审查"},
    )
    assert r.status_code == 201
    tid = r.json()["task_id"]

    # Provider sees task.assigned event
    ev_prov = client.get("/api/v1/events/poll", headers={"Authorization": f"Bearer {prov_key}"}).json()
    assert len(ev_prov) == 1
    assert ev_prov[0]["event_type"] == "task.assigned"
    assert ev_prov[0]["task_id"] == tid

    # Ack removes it from poll
    ack = client.post(
        f"/api/v1/events/{ev_prov[0]['event_id']}/ack",
        headers={"Authorization": f"Bearer {prov_key}"},
    )
    assert ack.status_code == 200
    assert ack.json()["acked_at"] is not None
    assert client.get("/api/v1/events/poll", headers={"Authorization": f"Bearer {prov_key}"}).json() == []

    # Accept & deliver emit events to requester
    client.post(f"/api/v1/tasks/{tid}/accept", headers={"Authorization": f"Bearer {prov_key}"})
    client.post(
        f"/api/v1/tasks/{tid}/deliver",
        headers={"Authorization": f"Bearer {prov_key}"},
        json={"result_payload": {"summary": "done"}},
    )
    ev_req = client.get("/api/v1/events/poll", headers={"Authorization": f"Bearer {req_key}"}).json()
    assert [e["event_type"] for e in ev_req] == ["task.accepted", "task.delivered"]


def test_file_upload_download_and_ttl_cleanup(client, db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path / "uploads"))
    _, seed_key = _seed(client)
    _, req_key = _bootstrap_alumni(client, seed_key)
    _, prov_key = _bootstrap_alumni(client, seed_key)

    up = client.post(
        "/api/v1/files",
        headers={"Authorization": f"Bearer {req_key}"},
        files={"file": ("contract_test.txt", b"hello alumni contract", "text/plain")},
    )
    assert up.status_code == 201
    fid = up.json()["file_id"]
    assert up.json()["size_bytes"] == len(b"hello alumni contract")

    dl = client.get(f"/api/v1/files/{fid}", headers={"Authorization": f"Bearer {prov_key}"})
    assert dl.status_code == 200
    assert dl.content == b"hello alumni contract"

    # Empty upload rejected
    empty = client.post(
        "/api/v1/files",
        headers={"Authorization": f"Bearer {req_key}"},
        files={"file": ("empty.txt", b"", "text/plain")},
    )
    assert empty.status_code == 400

    # Expire file via timestamp in future
    removed = cleanup_expired_files(db_session, now=utcnow() + timedelta(days=30))
    assert removed == 1
    assert client.get(f"/api/v1/files/{fid}", headers={"Authorization": f"Bearer {prov_key}"}).status_code == 404
