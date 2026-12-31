from typing import Any

from jsonschema import Draft202012Validator, ValidationError

SCHEMAS: dict[str, dict[str, Any]] = {
    "onboarding_v1": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "required": ["company_name", "industry_tags", "main_business", "summary"],
        "properties": {
            "company_name": {"type": "string", "minLength": 1},
            "unified_social_credit_code": {"type": "string"},
            "legal_representative": {"type": "string"},
            "registered_capital": {"type": "string"},
            "industry_tags": {
                "type": "array",
                "items": {"type": "string", "minLength": 1},
                "minItems": 1,
            },
            "main_business": {"type": "string", "minLength": 1},
            "website": {"type": "string"},
            "wechat_official_account": {"type": "string"},
            "summary": {"type": "string", "minLength": 1},
            "recommended_capabilities": {
                "type": "array",
                "items": {"type": "string"},
            },
        },
        "additionalProperties": True,
    },
    "generic_deliverable_v1": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "required": ["summary"],
        "properties": {
            "summary": {"type": "string", "minLength": 1},
            "findings": {
                "type": "array",
                "items": {"type": "object"},
            },
            "attachments": {
                "type": "array",
                "items": {"type": "string", "minLength": 1},
            },
            "result_bundle": {"type": "object"},
            "reviewer_confirmed": {"type": "boolean"},
        },
        "additionalProperties": True,
    },
    "routing_v1": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "required": [
            "intent_summary",
            "recommended_mode",
            "matched_skills",
            "matched_providers",
            "privacy_notice",
        ],
        "properties": {
            "intent_summary": {"type": "string", "minLength": 1},
            "recommended_mode": {"type": "string", "enum": ["local_skill", "remote_delegated"]},
            "suggested_fulfillment_mode": {
                "type": "string",
                "enum": ["agent_only", "human_agent_collab", "human_only"],
            },
            "matched_skills": {"type": "array", "items": {"type": "object"}},
            "matched_providers": {"type": "array", "items": {"type": "object"}},
            "privacy_notice": {"type": "string", "minLength": 1},
        },
        "additionalProperties": True,
    },
}


class SchemaValidationFailed(ValueError):
    def __init__(self, schema_id: str, errors: list[str]) -> None:
        self.schema_id = schema_id
        self.errors = errors
        super().__init__(f"Payload failed schema '{schema_id}': {'; '.join(errors)}")


def validate_payload(schema_id: str, payload: dict[str, Any]) -> None:
    schema = SCHEMAS.get(schema_id)
    if schema is None:
        raise SchemaValidationFailed(schema_id, [f"Unknown schema_id '{schema_id}'"])

    validator = Draft202012Validator(schema)
    errs = sorted(validator.iter_errors(payload), key=lambda e: list(e.path))
    if errs:
        messages = []
        for err in errs:
            loc = ".".join(str(p) for p in err.path) or "$"
            messages.append(f"{loc}: {err.message}")
        raise SchemaValidationFailed(schema_id, messages)
