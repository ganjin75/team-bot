"""M19 security & quality hardening tests: rate limits, streaming upload caps, XSS-safe downloads, batch ack, full SHA-256."""

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.config import settings
from app.services import events as event_service
from app.services.ratelimit import reset_memory_limits


def test_open_join_rate_limit_and_toggle(client: TestClient, monkeypatch) -> None:
    reset_memory_limits()
    monkeypatch.setattr(settings, "open_join_rate_limit_per_hour", 2)
    headers = {"X-Forwarded-For": "203.0.113.10"}

    r1 = client.post("/api/v1/bootstrap/open", json={}, headers=headers)
    assert r1.status_code == 201
    r2 = client.post("/api/v1/bootstrap/open", json={}, headers=headers)
    assert r2.status_code == 201
    r3 = client.post("/api/v1/bootstrap/open", json={}, headers=headers)
    assert r3.status_code == 429
    assert int(r3.headers["retry-after"]) >= 1

    # Different IP is unaffected
    r_other = client.post("/api/v1/bootstrap/open", json={}, headers={"X-Forwarded-For": "203.0.113.11"})
    assert r_other.status_code == 201

    # Self-hoster toggle ALLOW_OPEN_JOIN=false returns 403
    monkeypatch.setattr(settings, "allow_open_join", False)
    r_disabled = client.post("/api/v1/bootstrap/open", json={}, headers={"X-Forwarded-For": "203.0.113.12"})
    assert r_disabled.status_code == 403


def test_streaming_upload_limit_and_xss_safe_download_headers(client: TestClient, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    monkeypatch.setattr(settings, "upload_max_bytes", 1024)

    join = client.post("/api/v1/bootstrap/open", json={}).json()
    auth = {"Authorization": f"Bearer {join['agent_api_key']}"}

    # Oversized payload rejected with 413 during chunked stream read
    too_big = client.post(
        "/api/v1/files",
        headers=auth,
        files={"file": ("big.bin", b"A" * 2048, "application/octet-stream")},
    )
    assert too_big.status_code == 413

    # HTML upload must never be served inline as text/html (stored XSS prevention)
    ok = client.post(
        "/api/v1/files",
        headers=auth,
        files={"file": ("evil.html", b"<script>alert(1)</script>", "text/html")},
    )
    assert ok.status_code == 201
    file_id = ok.json()["file_id"]

    dl = client.get(f"/api/v1/files/{file_id}", headers=auth)
    assert dl.status_code == 200
    assert dl.headers["x-content-type-options"] == "nosniff"
    assert "attachment" in dl.headers["content-disposition"].lower()
    assert dl.headers["content-type"].startswith("application/octet-stream")


def test_events_since_filter_and_agent_scoped_batch_ack(client: TestClient, db_session) -> None:
    a1 = client.post("/api/v1/bootstrap/open", json={}).json()
    a2 = client.post("/api/v1/bootstrap/open", json={}).json()
    h1 = {"Authorization": f"Bearer {a1['agent_api_key']}"}
    h2 = {"Authorization": f"Bearer {a2['agent_api_key']}"}

    t_old = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    t_new = t_old + timedelta(hours=2)
    e1 = event_service.emit_event(db_session, a1["agent_id"], "task.completed", payload={"n": 1}, now=t_old)
    e2 = event_service.emit_event(db_session, a1["agent_id"], "task.completed", payload={"n": 2}, now=t_new)
    e_other = event_service.emit_event(db_session, a2["agent_id"], "task.completed", payload={"n": 9}, now=t_new)
    db_session.commit()

    # Digest with `since` returns only events at or after `since`
    filtered = client.get("/api/v1/events/digest", params={"since": "2026-01-01T01:00:00Z"}, headers=h1)
    assert filtered.status_code == 200
    assert filtered.json()["event_ids"] == [e2.event_id]

    # Batch ack cannot ack another agent's event_id
    ack = client.post(
        "/api/v1/events/ack-batch",
        headers=h1,
        json={"event_ids": [e1.event_id, e2.event_id, e_other.event_id]},
    )
    assert ack.status_code == 200
    assert set(ack.json()["acked_event_ids"]) == {e1.event_id, e2.event_id}

    # Agent 2's event remains unacked
    d2 = client.get("/api/v1/events/digest", headers=h2).json()
    assert d2["event_ids"] == [e_other.event_id]


def test_security_headers_full_sha256_manifest_and_agent_card(client: TestClient) -> None:
    root = client.get("/", headers={"Accept": "text/html"})
    assert root.status_code == 200
    assert root.headers["x-content-type-options"] == "nosniff"
    assert root.headers["x-frame-options"] == "DENY"
    assert root.headers["referrer-policy"] == "no-referrer"
    assert "github.com/ganjin75/team-bot" in root.text
    assert "合同初筛" not in root.text

    idx = client.get("/skills/index.json").json()
    onboard_files = idx["skills"]["alumni-onboard"]
    assert all(len(f["sha256_full"]) == 64 for f in onboard_files)

    card = client.get("/.well-known/agent-card.json").json()
    assert card["license"] == "MIT"
    assert card["repository"] == "https://github.com/ganjin75/team-bot"
    assert card["connection_modes"] == ["on_demand_pull", "always_on_watch"]
    assert card["discovery"]["open_join"].endswith("/api/v1/bootstrap/open")
