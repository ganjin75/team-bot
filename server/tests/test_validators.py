import pytest

from app.validators import SchemaValidationFailed, validate_payload


def test_onboarding_schema_valid() -> None:
    payload = {
        "company_name": "XX精密制造有限公司",
        "industry_tags": ["高端装备", "精密制造"],
        "main_business": "工业机器人减速器与精密零部件研发制造",
        "summary": "长三角精密制造企业，主营机器人核心零部件。",
    }
    validate_payload("onboarding_v1", payload)


def test_onboarding_schema_missing_required() -> None:
    with pytest.raises(SchemaValidationFailed) as exc_info:
        validate_payload("onboarding_v1", {"company_name": "XX公司"})
    assert "industry_tags" in str(exc_info.value)


def test_generic_deliverable_valid_and_invalid() -> None:
    validate_payload("generic_deliverable_v1", {"summary": "发现3处高风险违约条款", "reviewer_confirmed": True})
    with pytest.raises(SchemaValidationFailed):
        validate_payload("generic_deliverable_v1", {"summary": ""})


def test_unknown_schema_raises() -> None:
    with pytest.raises(SchemaValidationFailed):
        validate_payload("does_not_exist_v1", {"a": 1})
