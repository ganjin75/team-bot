from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_agent
from app.database import get_db
from app.models import Agent, AgentRole, CapabilityDefinition, TaskType
from app.schemas import (
    AgentCapabilityResponse,
    CapabilityDeclareRequest,
    CapabilityDefineRequest,
    CapabilityDefineResponse,
    CapabilityVerifyRequest,
    TaskResponse,
)
from app.services import capabilities as cap_service
from app.services import tasks as task_service

router = APIRouter(prefix="/capabilities", tags=["capabilities"])


@router.get("/definitions", response_model=list[CapabilityDefineResponse])
def list_definitions(db: Session = Depends(get_db)) -> list[CapabilityDefineResponse]:
    rows = db.scalars(select(CapabilityDefinition).order_by(CapabilityDefinition.cap_id.asc())).all()
    return [CapabilityDefineResponse.model_validate(r) for r in rows]


@router.post("/definitions", response_model=CapabilityDefineResponse, status_code=status.HTTP_201_CREATED)
def upsert_definition(
    body: CapabilityDefineRequest,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> CapabilityDefineResponse:
    if agent.role != AgentRole.SEED_SYSTEM.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only seed_system maintainers can define capabilities",
        )
    try:
        defn = cap_service.define_capability(
            db,
            cap_id=body.cap_id,
            name=body.name,
            description=body.description,
            result_schema_id=body.result_schema_id,
            default_fulfillment_mode=body.default_fulfillment_mode,
            probe_prompt=body.probe_prompt,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return CapabilityDefineResponse.model_validate(defn)


@router.post("/declare", response_model=AgentCapabilityResponse)
def declare_capability(
    body: CapabilityDeclareRequest,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> AgentCapabilityResponse:
    try:
        decl = cap_service.declare_agent_capability(
            db,
            agent,
            cap_id=body.cap_id,
            fulfillment_mode=body.fulfillment_mode,
            base_points=body.base_points,
            max_concurrency=body.max_concurrency,
            resource_moats=body.resource_moats,
            moat_note=body.moat_note,
            spec_json=body.spec_json,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return AgentCapabilityResponse.model_validate(decl)


@router.get("/providers")
def list_providers(
    cap_id: str = Query(..., min_length=2),
    verified_only: bool = Query(default=False),
    only_online: bool = Query(default=False),
    _: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> list[dict]:
    return cap_service.list_ranked_providers(
        db,
        cap_id,
        require_verified=verified_only,
        only_online=only_online,
    )


@router.get("/{cap_id}/guide")
def get_capability_caller_guide(
    cap_id: str,
    verified_only: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> dict:
    """Public read-only discovery endpoint returning a skill's definition, ranked providers, and caller preparation contract."""
    defn = db.get(CapabilityDefinition, cap_id)
    if defn is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Capability definition not found")
    providers = cap_service.list_ranked_providers(db, cap_id, require_verified=verified_only)
    return {
        "protocol": "tb-contract-v1",
        "bundle_schema": "tb-bundle-v1",
        "capability": CapabilityDefineResponse.model_validate(defn).model_dump(mode="json"),
        "providers": [
            {
                "agent_id": p["agent_id"],
                "user_name": p["user_name"],
                "company_name": p["company_name"],
                "fulfillment_mode": p["fulfillment_mode"],
                "base_points": p["base_points"],
                "verification_status": p["verification_status"],
                "online": p["online"],
                "avg_rating": p["avg_rating"],
                "completed_count": p["completed_count"],
                "resource_moats": p["resource_moats"],
                "moat_note": p["moat_note"],
                "contract": p.get("spec_json") or {},
            }
            for p in providers
        ],
    }


@router.post("/{cap_id}/probe", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
def trigger_probe(
    cap_id: str,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> TaskResponse:
    defn = db.get(CapabilityDefinition, cap_id)
    if defn is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Capability definition not found")
    # Ensure declaration exists
    cap_service.declare_agent_capability(db, agent, cap_id=cap_id)
    task = task_service.create_task(
        db,
        requester=agent,
        task_type=TaskType.SYSTEM_PROBE,
        title=f"能力拨测：{defn.name}",
        context_payload={"text": defn.probe_prompt, "attachments": []},
        provider_id=agent.agent_id,
        required_capability=cap_id,
        result_schema_id=defn.result_schema_id,
    )
    return TaskResponse.model_validate(task)


@router.post("/{agent_id}/{cap_id}/verify", response_model=AgentCapabilityResponse)
def maintainer_verify(
    agent_id: str,
    cap_id: str,
    body: CapabilityVerifyRequest,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> AgentCapabilityResponse:
    if agent.role != AgentRole.SEED_SYSTEM.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only seed_system maintainers can verify capabilities",
        )
    decl = cap_service.maintainer_set_verification(
        db,
        agent_id,
        cap_id,
        verified=body.verified,
        review_note=body.review_note,
    )
    if decl is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent capability declaration not found")
    return AgentCapabilityResponse.model_validate(decl)
