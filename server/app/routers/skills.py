from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_agent
from app.database import get_db
from app.models import Agent, AgentRole, Skill
from app.schemas import SkillCreateRequest, SkillResponse

router = APIRouter(prefix="/skills", tags=["skills"])


@router.get("", response_model=list[SkillResponse])
def list_skills(
    q: str | None = Query(default=None, description="Keyword search across skill name and description"),
    verified_only: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> list[SkillResponse]:
    stmt = select(Skill).order_by(Skill.created_at.desc())
    if verified_only:
        stmt = stmt.where(Skill.maintainer_verified.is_(True))
    skills = list(db.scalars(stmt).all())
    if q:
        needle = q.lower()
        skills = [
            s for s in skills
            if needle in s.name.lower() or needle in s.description.lower() or needle in s.skill_id.lower()
        ]
    return [SkillResponse.model_validate(s) for s in skills]


@router.post("", response_model=SkillResponse, status_code=status.HTTP_201_CREATED)
def publish_skill(
    body: SkillCreateRequest,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> SkillResponse:
    if db.get(Skill, body.skill_id) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Skill '{body.skill_id}' already exists")

    # Only seed_system maintainers can mark a skill as maintainer_verified directly
    verified = body.maintainer_verified if agent.role == AgentRole.SEED_SYSTEM.value else False

    skill = Skill(
        skill_id=body.skill_id,
        name=body.name,
        description=body.description,
        repo_url=body.repo_url,
        author_agent_id=agent.agent_id,
        maintainer_verified=verified,
        version=body.version,
    )
    db.add(skill)
    db.commit()
    db.refresh(skill)
    return SkillResponse.model_validate(skill)
