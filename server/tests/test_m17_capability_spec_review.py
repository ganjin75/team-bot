"""M17 tests: structured capability spec_json declaration, pending review queue, and maintainer gatekeeping."""

from fastapi.testclient import TestClient

from app.config import settings


def test_capability_spec_declaration_and_admin_review_gate(client: TestClient) -> None:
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
    alumni_id = boot["agent_id"]
    alumni_key = boot["agent_api_key"]

    spec = {
        "models": ["Flux.2 9B", "Krea2 Turbo"],
        "resolutions": ["1024x1024", "1280x720", "720x1280"],
        "output_format": "png",
        "typical_latency_seconds": 15,
        "limitations": "合规内容",
    }
    decl = client.post(
        "/api/v1/capabilities/declare",
        headers={"Authorization": f"Bearer {alumni_key}"},
        json={
            "cap_id": "comfyui_image_generation",
            "fulfillment_mode": "agent_only",
            "base_points": 5,
            "resource_moats": ["compute_hardware"],
            "moat_note": "本地 GPU ComfyUI",
            "spec_json": spec,
        },
    )
    assert decl.status_code == 200
    d = decl.json()
    assert d["verification_status"] == "unverified"
    assert d["spec_json"]["models"] == ["Flux.2 9B", "Krea2 Turbo"]

    # Not yet visible in verified_only public marketplace
    pub_before = client.get(
        "/api/v1/capabilities/providers?cap_id=comfyui_image_generation&verified_only=true",
        headers={"Authorization": f"Bearer {seed_key}"},
    ).json()
    assert pub_before == []

    # Appears in admin pending review queue & notifies seed_system
    pending = client.get(
        "/api/v1/admin/capabilities/pending",
        headers={"X-Admin-Token": settings.bootstrap_admin_token},
    ).json()
    assert len(pending) == 1
    assert pending[0]["cap_id"] == "comfyui_image_generation"
    assert pending[0]["spec_json"]["resolutions"] == ["1024x1024", "1280x720", "720x1280"]

    seed_digest = client.get("/api/v1/events/digest", headers={"Authorization": f"Bearer {seed_key}"}).json()
    assert any(e["event_type"] == "capability.declared_for_review" for e in seed_digest["silent_updates"])

    # Admin approves after audit/probe -> emits capability.reviewed & opens publicly
    approved = client.post(
        f"/api/v1/admin/capabilities/{alumni_id}/comfyui_image_generation/verify",
        headers={"X-Admin-Token": settings.bootstrap_admin_token},
        json={"verified": True, "review_note": "规格清晰且实测出图通过，正式对外开放。"},
    )
    assert approved.status_code == 200
    assert approved.json()["verification_status"] == "maintainer_verified"
    assert "正式对外开放" in approved.json()["review_note"]

    pub_after = client.get(
        "/api/v1/capabilities/providers?cap_id=comfyui_image_generation&verified_only=true",
        headers={"Authorization": f"Bearer {seed_key}"},
    ).json()
    assert len(pub_after) == 1
    assert pub_after[0]["is_public"] is True
    assert pub_after[0]["spec_json"]["models"] == ["Flux.2 9B", "Krea2 Turbo"]

    al_digest = client.get("/api/v1/events/digest", headers={"Authorization": f"Bearer {alumni_key}"}).json()
    assert any(e["event_type"] == "capability.reviewed" for e in al_digest["silent_updates"])
