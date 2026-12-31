"""Deterministic content-addressed versioning for self-hosted skills."""

import hashlib
from pathlib import Path
from typing import Any

from app.config import settings


def resolve_skills_root() -> Path:
    p = Path(settings.skills_dir)
    if not p.is_absolute():
        p = (Path(__file__).resolve().parent.parent.parent / p).resolve()
    return p


def build_skills_manifest() -> dict[str, Any]:
    """Compute per-file SHA-256, per-skill version hash, and overall skills_manifest_hash."""
    root = resolve_skills_root()
    base = settings.public_base_url.rstrip("/")
    skills: dict[str, list[dict[str, Any]]] = {}
    skill_versions: dict[str, str] = {}
    overall_hasher = hashlib.sha256()

    if root.is_dir():
        per_skill_hashers: dict[str, Any] = {}
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            rel_parts = path.relative_to(root).parts
            if any(part.startswith(".") or part == "__pycache__" for part in rel_parts):
                continue
            rel = path.relative_to(root).as_posix()
            raw = path.read_bytes()
            sha = hashlib.sha256(raw).hexdigest()
            skill_name = rel_parts[0]
            per_skill_hashers.setdefault(skill_name, hashlib.sha256()).update(f"{rel}:{sha}\n".encode("utf-8"))
            overall_hasher.update(f"{rel}:{sha}\n".encode("utf-8"))
            skills.setdefault(skill_name, []).append(
                {
                    "path": rel,
                    "url": f"{base}/skills/{rel}",
                    "sha256": sha[:12],
                    "sha256_full": sha,
                    "size": len(raw),
                }
            )
        for sname, h in per_skill_hashers.items():
            skill_versions[sname] = h.hexdigest()[:12]

    return {
        "platform_version": settings.platform_version,
        "skills_manifest_hash": overall_hasher.hexdigest()[:12],
        "skills_base_url": f"{base}/skills",
        "agent_guide_url": f"{base}/agent-guide.md",
        "skill_versions": skill_versions,
        "skills": skills,
    }
