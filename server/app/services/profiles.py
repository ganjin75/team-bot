"""Pure deterministic helpers for alumni profile completeness.

Separates minimal owner inputs (name + company) from platform-enriched research
fields (industry tags, main business, external sources) so bosses are never asked
to manually fill out information the seed agent should collect automatically.
"""

from typing import Any

from app.models import Agent


def compute_profile_completeness(agent: Agent) -> dict[str, Any]:
    missing_owner: list[str] = []
    if not (agent.user_name or "").strip():
        missing_owner.append("user_name")
    if not (agent.company_name or "").strip():
        missing_owner.append("company_name")

    profile = agent.company_profile or {}
    missing_platform: list[str] = []
    if not profile.get("industry_tags"):
        missing_platform.append("industry_tags")
    if not str(profile.get("main_business") or "").strip():
        missing_platform.append("main_business")
    if not (str(profile.get("website") or "").strip() or str(profile.get("unified_social_credit_code") or "").strip()):
        missing_platform.append("external_evidence")

    owner_score = (2 - len(missing_owner)) * 20  # 0..40
    platform_score = (3 - len(missing_platform)) * 20  # 0..60
    return {
        "score": owner_score + platform_score,
        "owner_input_complete": len(missing_owner) == 0,
        "missing_owner_inputs": missing_owner,
        "platform_enriched": len(missing_platform) == 0,
        "missing_platform_fields": missing_platform,
    }
