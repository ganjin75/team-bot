"""M20 tests: Broker Protocol v1 (tb-contract-v1 caller guides + tb-bundle-v1 multimodal context/result bundles)."""

from fastapi.testclient import TestClient

from app.config import settings


VALID_CONTRACT = {
    "contract_version": "tb-contract-v1",
    "summary": "Generate brand visuals from reference images and optional audio/video brief",
    "caller_guide_md": "Put TASK.md at root and at least 1 reference image in refs/.",
    "input_bundle": {
        "entry_doc": "TASK.md",
        "required_sections": ["目标与用途", "风格要求"],
        "required_files": [
            {
                "slot": "reference_images",
                "pattern": "refs/*.{png,jpg,webp}",
                "media_types": ["image"],
                "min_count": 1,
                "max_count": 4,
                "max_size_mb": 10,
                "description": "Reference style or subject images",
            }
        ],
        "optional_files": [
            {
                "slot": "voice_brief",
                "pattern": "audio/*.{mp3,m4a,wav}",
                "media_types": ["audio"],
                "max_count": 1,
                "max_size_mb": 20,
                "description": "Optional voice notes",
            }
        ],
        "example_tree": ["TASK.md", "refs/ref-01.png", "audio/brief.m4a (optional)"],
    },
    "output_bundle": {
        "entry_doc": "RESULT.md",
        "media_types": ["markdown", "image"],
        "description": "RESULT.md + generated PNG images",
    },
    "sla": {"typical_latency_seconds": 60, "max_bundle_mb": 50},
}


def _upload(client: TestClient, auth: dict[str, str], filename: str, data: bytes, mime: str) -> dict:
    r = client.post("/api/v1/files", headers=auth, files={"file": (filename, data, mime)})
    assert r.status_code == 201, r.text
    return r.json()


def test_capability_contract_validation_and_public_guide(client: TestClient) -> None:
    provider = client.post("/api/v1/bootstrap/open", json={}).json()
    h_prov = {"Authorization": f"Bearer {provider['agent_api_key']}"}
    client.post(
        "/api/v1/agents/register",
        headers=h_prov,
        json={"user_name": "Studio", "company_name": "Visual Lab", "capabilities": []},
    )

    # Invalid contract (unsupported media_type) must be rejected with 400
    bad = client.post(
        "/api/v1/capabilities/declare",
        headers=h_prov,
        json={
            "cap_id": "brand_poster_v1",
            "base_points": 10,
            "spec_json": {
                "contract_version": "tb-contract-v1",
                "input_bundle": {
                    "entry_doc": "TASK.md",
                    "required_files": [{"slot": "bin", "media_types": ["executable"]}],
                },
            },
        },
    )
    assert bad.status_code == 400

    # Valid contract succeeds and is discoverable via public GET /capabilities/{cap_id}/guide (no auth)
    ok = client.post(
        "/api/v1/capabilities/declare",
        headers=h_prov,
        json={
            "cap_id": "brand_poster_v1",
            "fulfillment_mode": "agent_only",
            "base_points": 10,
            "resource_moats": ["compute_hardware"],
            "moat_note": "Local GPU + ComfyUI",
            "spec_json": VALID_CONTRACT,
        },
    )
    assert ok.status_code == 200

    guide_resp = client.get("/api/v1/capabilities/brand_poster_v1/guide")
    assert guide_resp.status_code == 200
    guide = guide_resp.json()
    assert guide["protocol"] == "tb-contract-v1"
    assert guide["bundle_schema"] == "tb-bundle-v1"
    assert guide["capability"]["cap_id"] == "brand_poster_v1"
    assert len(guide["providers"]) == 1
    assert guide["providers"][0]["contract"]["input_bundle"]["required_files"][0]["slot"] == "reference_images"


def test_multimodal_context_and_result_bundles_end_to_end(client: TestClient, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))

    req = client.post("/api/v1/bootstrap/open", json={}).json()
    prov = client.post("/api/v1/bootstrap/open", json={}).json()
    h_req = {"Authorization": f"Bearer {req['agent_api_key']}"}
    h_prov = {"Authorization": f"Bearer {prov['agent_api_key']}"}

    # Upload multimodal context files: TASK.md + image + video + audio
    f_md = _upload(client, h_req, "TASK.md", b"# Poster Task\nSee refs/logo.png\n", "text/markdown")
    f_img = _upload(client, h_req, "logo.png", b"\x89PNG\r\n\x1a\nfakeimg", "image/png")
    f_vid = _upload(client, h_req, "demo.mp4", b"\x00\x00\x00\x18ftypmp42fakevid", "video/mp4")
    f_aud = _upload(client, h_req, "brief.m4a", b"\x00\x00\x00\x18ftypM4A fakeaud", "audio/mp4")

    # 1. Invalid bundle: missing TASK.md -> 400
    missing_md = client.post(
        "/api/v1/tasks",
        headers=h_req,
        json={
            "task_type": "commercial.delegated",
            "provider_id": prov["agent_id"],
            "title": "Missing entry doc",
            "context_payload": {
                "text": "no TASK.md",
                "context_bundle": {
                    "schema": "tb-bundle-v1",
                    "entry_doc": "TASK.md",
                    "files": [{"path": "refs/logo.png", "file_id": f_img["file_id"], "media_type": "image"}],
                },
            },
        },
    )
    assert missing_md.status_code == 400
    assert "TASK.md" in missing_md.text

    # 2. Invalid bundle: path traversal / hidden file / mismatched sha256 -> 400
    bad_path = client.post(
        "/api/v1/tasks",
        headers=h_req,
        json={
            "task_type": "commercial.delegated",
            "provider_id": prov["agent_id"],
            "title": "Bad path",
            "context_payload": {
                "context_bundle": {
                    "schema": "tb-bundle-v1",
                    "entry_doc": "TASK.md",
                    "files": [
                        {"path": "TASK.md", "file_id": f_md["file_id"]},
                        {"path": "../secret.txt", "file_id": f_img["file_id"]},
                    ],
                },
            },
        },
    )
    assert bad_path.status_code == 400

    bad_sha = client.post(
        "/api/v1/tasks",
        headers=h_req,
        json={
            "task_type": "commercial.delegated",
            "provider_id": prov["agent_id"],
            "title": "Bad sha",
            "context_payload": {
                "context_bundle": {
                    "schema": "tb-bundle-v1",
                    "entry_doc": "TASK.md",
                    "files": [
                        {"path": "TASK.md", "file_id": f_md["file_id"], "sha256": "0" * 64},
                    ],
                },
            },
        },
    )
    assert bad_sha.status_code == 400

    # 3. Valid full multimodal context bundle succeeds and server enriches counts & checksums
    created = client.post(
        "/api/v1/tasks",
        headers=h_req,
        json={
            "task_type": "commercial.delegated",
            "provider_id": prov["agent_id"],
            "title": "Multimodal Brand Poster",
            "context_payload": {
                "text": "Poster Task",
                "context_bundle": {
                    "schema": "tb-bundle-v1",
                    "entry_doc": "TASK.md",
                    "files": [
                        {"path": "TASK.md", "file_id": f_md["file_id"], "sha256": f_md["sha256"]},
                        {"path": "refs/logo.png", "file_id": f_img["file_id"], "sha256": f_img["sha256"]},
                        {"path": "video/demo.mp4", "file_id": f_vid["file_id"], "sha256": f_vid["sha256"]},
                        {"path": "audio/brief.m4a", "file_id": f_aud["file_id"], "sha256": f_aud["sha256"]},
                    ],
                },
            },
        },
    )
    assert created.status_code == 201, created.text
    task = created.json()
    cb = task["context_payload"]["context_bundle"]
    assert cb["file_count"] == 4
    assert cb["media_counts"] == {"markdown": 1, "image": 1, "video": 1, "audio": 1}

    # Provider accepts & delivers with a multimodal result_bundle
    assert client.post(f"/api/v1/tasks/{task['task_id']}/accept", headers=h_prov).status_code == 200

    f_res_md = _upload(client, h_prov, "RESULT.md", b"# Delivery\nGenerated outputs/poster.png\n", "text/markdown")
    f_res_img = _upload(client, h_prov, "poster.png", b"\x89PNG\r\n\x1a\nfinalposter", "image/png")

    # Missing RESULT.md in result_bundle rejected with 422
    bad_del = client.post(
        f"/api/v1/tasks/{task['task_id']}/deliver",
        headers=h_prov,
        json={
            "result_payload": {
                "summary": "missing RESULT.md",
                "result_bundle": {
                    "schema": "tb-bundle-v1",
                    "entry_doc": "RESULT.md",
                    "files": [{"path": "outputs/poster.png", "file_id": f_res_img["file_id"]}],
                },
            }
        },
    )
    assert bad_del.status_code == 422

    # Valid result_bundle accepted
    ok_del = client.post(
        f"/api/v1/tasks/{task['task_id']}/deliver",
        headers=h_prov,
        json={
            "result_payload": {
                "summary": "Delivered brand poster bundle",
                "result_bundle": {
                    "schema": "tb-bundle-v1",
                    "entry_doc": "RESULT.md",
                    "files": [
                        {"path": "RESULT.md", "file_id": f_res_md["file_id"], "sha256": f_res_md["sha256"]},
                        {"path": "outputs/poster.png", "file_id": f_res_img["file_id"], "sha256": f_res_img["sha256"]},
                    ],
                },
            }
        },
    )
    assert ok_del.status_code == 200, ok_del.text
    rb = ok_del.json()["result_payload"]["result_bundle"]
    assert rb["file_count"] == 2
    assert rb["media_counts"] == {"markdown": 1, "image": 1}
