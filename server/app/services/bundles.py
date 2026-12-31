"""Standardized Multimodal Context Bundle (tb-bundle-v1) & Capability Contract (tb-contract-v1) validation."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any

from sqlalchemy.orm import Session

from app.models import FileAttachment

BUNDLE_SCHEMA_V1 = "tb-bundle-v1"
CONTRACT_VERSION_V1 = "tb-contract-v1"
MAX_BUNDLE_FILES = 100

EXTENSION_MEDIA_TYPE: dict[str, str] = {
    # Markdown
    ".md": "markdown",
    # Images
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".gif": "image",
    # Video
    ".mp4": "video",
    ".mov": "video",
    ".webm": "video",
    # Audio
    ".mp3": "audio",
    ".wav": "audio",
    ".m4a": "audio",
    ".ogg": "audio",
    ".flac": "audio",
    ".aac": "audio",
    # Supporting structured/text documents
    ".txt": "document",
    ".json": "document",
    ".csv": "document",
    ".yaml": "document",
    ".yml": "document",
    ".pdf": "document",
}

VALID_MEDIA_TYPES = frozenset({"markdown", "image", "video", "audio", "document"})


class BundleValidationError(ValueError):
    """Raised when a tb-bundle-v1 manifest or tb-contract-v1 spec violates protocol rules."""


def classify_extension(rel_path: str) -> str:
    suffix = PurePosixPath(rel_path).suffix.lower()
    media_type = EXTENSION_MEDIA_TYPE.get(suffix)
    if media_type is None:
        allowed = ", ".join(sorted(EXTENSION_MEDIA_TYPE.keys()))
        raise BundleValidationError(
            f"Unsupported file extension '{suffix or '(none)'}' for '{rel_path}'. Allowed: {allowed}"
        )
    return media_type


def normalize_bundle_rel_path(raw_path: Any) -> str:
    if not isinstance(raw_path, str):
        raise BundleValidationError("Bundle file path must be a string")
    cleaned = raw_path.strip().replace("\\", "/")
    if not cleaned or "\x00" in cleaned or cleaned.startswith("/"):
        raise BundleValidationError(f"Invalid bundle relative path: {raw_path!r}")
    parts = PurePosixPath(cleaned).parts
    if not parts:
        raise BundleValidationError(f"Empty bundle path: {raw_path!r}")
    for part in parts:
        if part in ("", ".", "..") or part.startswith("."):
            raise BundleValidationError(
                f"Unsafe or hidden path segment '{part}' in bundle path '{raw_path}'"
            )
    normalized = "/".join(parts)
    if len(normalized) > 255:
        raise BundleValidationError(f"Bundle path exceeds 255 characters: '{normalized[:60]}...'")
    return normalized


def validate_and_enrich_bundle(
    db: Session,
    bundle: dict[str, Any],
    *,
    default_entry_doc: str = "TASK.md",
) -> dict[str, Any]:
    """Validate a tb-bundle-v1 manifest and cross-check every file_id against FileAttachment."""
    if not isinstance(bundle, dict):
        raise BundleValidationError("Bundle manifest must be a JSON object")
    schema = bundle.get("schema", BUNDLE_SCHEMA_V1)
    if schema != BUNDLE_SCHEMA_V1:
        raise BundleValidationError(f"Unsupported bundle schema '{schema}' (expected '{BUNDLE_SCHEMA_V1}')")

    entry_doc = normalize_bundle_rel_path(bundle.get("entry_doc") or default_entry_doc)
    if not entry_doc.lower().endswith(".md"):
        raise BundleValidationError(f"Bundle entry_doc '{entry_doc}' must be a Markdown (.md) file")

    raw_files = bundle.get("files")
    if not isinstance(raw_files, list) or len(raw_files) == 0:
        raise BundleValidationError("Bundle 'files' must be a non-empty list")
    if len(raw_files) > MAX_BUNDLE_FILES:
        raise BundleValidationError(f"Bundle contains too many files ({len(raw_files)} > {MAX_BUNDLE_FILES})")

    seen_paths: set[str] = set()
    enriched_files: list[dict[str, Any]] = []
    total_bytes = 0
    media_counts: dict[str, int] = {}

    for idx, entry in enumerate(raw_files):
        if not isinstance(entry, dict):
            raise BundleValidationError(f"Bundle files[{idx}] must be an object")
        rel_path = normalize_bundle_rel_path(entry.get("path"))
        if rel_path in seen_paths:
            raise BundleValidationError(f"Duplicate path '{rel_path}' in bundle")
        seen_paths.add(rel_path)

        media_type = classify_extension(rel_path)
        declared_mt = entry.get("media_type")
        if declared_mt is not None and declared_mt != media_type:
            raise BundleValidationError(
                f"Path '{rel_path}' declared media_type '{declared_mt}' does not match '{media_type}'"
            )

        file_id = str(entry.get("file_id") or "").strip()
        if not file_id:
            raise BundleValidationError(f"Missing file_id for bundle entry '{rel_path}'")

        rec = db.get(FileAttachment, file_id)
        if rec is None:
            raise BundleValidationError(f"Referenced file_id '{file_id}' for '{rel_path}' not found or expired")

        declared_sha = str(entry.get("sha256") or "").strip().lower()
        if declared_sha and declared_sha != rec.sha256.lower():
            raise BundleValidationError(
                f"SHA-256 mismatch for '{rel_path}' ({file_id}): expected {rec.sha256}, got {declared_sha}"
            )

        total_bytes += rec.size_bytes
        media_counts[media_type] = media_counts.get(media_type, 0) + 1
        enriched_files.append(
            {
                "path": rel_path,
                "file_id": rec.file_id,
                "media_type": media_type,
                "mime_type": rec.content_type,
                "size_bytes": rec.size_bytes,
                "sha256": rec.sha256,
            }
        )

    if entry_doc not in seen_paths:
        raise BundleValidationError(
            f"Required entry document '{entry_doc}' is missing from bundle files"
        )

    return {
        "schema": BUNDLE_SCHEMA_V1,
        "entry_doc": entry_doc,
        "file_count": len(enriched_files),
        "total_bytes": total_bytes,
        "media_counts": media_counts,
        "files": enriched_files,
    }


def _validate_slot_list(slots: Any, label: str) -> None:
    if slots is None:
        return
    if not isinstance(slots, list):
        raise BundleValidationError(f"input_bundle.{label} must be a list")
    for idx, slot in enumerate(slots):
        if not isinstance(slot, dict):
            raise BundleValidationError(f"input_bundle.{label}[{idx}] must be an object")
        name = str(slot.get("slot") or "").strip()
        if not name:
            raise BundleValidationError(f"input_bundle.{label}[{idx}] requires a non-empty 'slot' name")
        mts = slot.get("media_types")
        if mts is not None:
            if not isinstance(mts, list) or not mts:
                raise BundleValidationError(f"Slot '{name}' media_types must be a non-empty list")
            invalid = [m for m in mts if m not in VALID_MEDIA_TYPES]
            if invalid:
                raise BundleValidationError(
                    f"Slot '{name}' has invalid media_types {invalid}; allowed: {sorted(VALID_MEDIA_TYPES)}"
                )
        min_c = slot.get("min_count", 0)
        max_c = slot.get("max_count")
        if not isinstance(min_c, int) or min_c < 0:
            raise BundleValidationError(f"Slot '{name}' min_count must be a non-negative integer")
        if max_c is not None and (not isinstance(max_c, int) or max_c < max(1, min_c)):
            raise BundleValidationError(f"Slot '{name}' max_count must be an integer >= min_count")
        max_mb = slot.get("max_size_mb")
        if max_mb is not None and (not isinstance(max_mb, (int, float)) or max_mb <= 0):
            raise BundleValidationError(f"Slot '{name}' max_size_mb must be a positive number")


def validate_capability_contract(spec_json: dict[str, Any] | None) -> dict[str, Any]:
    """Validate tb-contract-v1 structure when present; keep legacy freeform spec_json compatible."""
    if not spec_json:
        return {}
    if not isinstance(spec_json, dict):
        raise BundleValidationError("spec_json must be a JSON object")

    has_contract = (
        spec_json.get("contract_version") == CONTRACT_VERSION_V1
        or "input_bundle" in spec_json
        or "output_bundle" in spec_json
    )
    if not has_contract:
        return dict(spec_json)

    ver = spec_json.get("contract_version")
    if ver is not None and ver != CONTRACT_VERSION_V1:
        raise BundleValidationError(
            f"Unsupported contract_version '{ver}' (expected '{CONTRACT_VERSION_V1}')"
        )

    if "caller_guide_md" in spec_json and not isinstance(spec_json["caller_guide_md"], str):
        raise BundleValidationError("caller_guide_md must be a string")

    input_bundle = spec_json.get("input_bundle")
    if input_bundle is not None:
        if not isinstance(input_bundle, dict):
            raise BundleValidationError("input_bundle must be an object")
        entry_doc = normalize_bundle_rel_path(input_bundle.get("entry_doc") or "TASK.md")
        if not entry_doc.lower().endswith(".md"):
            raise BundleValidationError("input_bundle.entry_doc must be a .md filename")
        req_sections = input_bundle.get("required_sections")
        if req_sections is not None and (
            not isinstance(req_sections, list) or not all(isinstance(s, str) and s.strip() for s in req_sections)
        ):
            raise BundleValidationError("input_bundle.required_sections must be a list of non-empty strings")
        _validate_slot_list(input_bundle.get("required_files"), "required_files")
        _validate_slot_list(input_bundle.get("optional_files"), "optional_files")

    output_bundle = spec_json.get("output_bundle")
    if output_bundle is not None:
        if not isinstance(output_bundle, dict):
            raise BundleValidationError("output_bundle must be an object")
        out_entry = normalize_bundle_rel_path(output_bundle.get("entry_doc") or "RESULT.md")
        if not out_entry.lower().endswith(".md"):
            raise BundleValidationError("output_bundle.entry_doc must be a .md filename")
        out_mts = output_bundle.get("media_types")
        if out_mts is not None:
            if not isinstance(out_mts, list) or any(m not in VALID_MEDIA_TYPES for m in out_mts):
                raise BundleValidationError(
                    f"output_bundle.media_types must only contain {sorted(VALID_MEDIA_TYPES)}"
                )

    return dict(spec_json)
