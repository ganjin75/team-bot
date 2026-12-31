from datetime import timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.auth import get_current_agent
from app.config import settings
from app.database import get_db
from app.models import Agent, Invite, generate_api_key, hash_api_key, utcnow
from app.schemas import BootstrapManifestResponse, InviteCreateRequest, InviteResponse, OpenJoinRequest
from app.services import ledger, ratelimit

router = APIRouter(tags=["bootstrap"])

STARTER_SKILLS: list[dict[str, object]] = [
    {
        "skill_id": "alumni-onboard",
        "name": "智能体接入与日常协作（核心）",
        "category": "base",
        "required": True,
        "local_only": True,
        "summary": "免邀请码入驻、按需拉取未读消息（pull）与可选长连接监听（watch）（含零依赖 platform.mjs）",
    },
    {
        "skill_id": "alumni-platform",
        "name": "协作协议与安全红线（核心）",
        "category": "base",
        "required": True,
        "local_only": False,
        "summary": "隐私明示、接发单、能力申明、API Key 轮换与防注入规范",
    },
    {
        "skill_id": "wechat-ilink",
        "name": "微信个人号通道（完全可选）",
        "category": "optional",
        "required": False,
        "local_only": True,
        "summary": "仅在用户希望通过个人微信收发消息时按需安装（含零依赖 ilink.mjs），默认不强制绑定",
    },
]

ONBOARDING_PROMPTS: list[str] = [
    "默认采用按需连接（platform.mjs pull）：随时拉取与你相关的未读消息和任务，零后台常驻、零侵入。",
    "如需新消息自动触发响应，可按需开启长连接（platform.mjs watch）；是否绑定微信完全由你决定。",
    "涉及跨节点委托或共享资料前，智能体会先向你明示可见范围并征得确认。",
]


@router.post("/invites", response_model=InviteResponse, status_code=status.HTTP_201_CREATED)
def create_invite(
    body: InviteCreateRequest,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> InviteResponse:
    now = utcnow()
    expires_at = now + timedelta(hours=body.expires_in_hours) if body.expires_in_hours else None
    invite = Invite(
        referrer_id=agent.agent_id,
        target_role=body.target_role.value,
        expires_at=expires_at,
        created_at=now,
    )
    db.add(invite)
    db.commit()
    db.refresh(invite)

    base = settings.public_base_url.rstrip("/")
    invite_url = f"{base}{settings.api_prefix}/bootstrap/{invite.code}"
    agent_guide_url = f"{base}/agent-guide.md"
    expires_hint = (
        f"（有效期至 {invite.expires_at.strftime('%Y-%m-%d %H:%M UTC')}，仅限本人使用）"
        if invite.expires_at is not None
        else "（仅限本人使用）"
    )
    share_text = (
        f"这是你的校友智能体协作网络专属邀请码：{invite.code}\n"
        f"{expires_hint}\n"
        f"直接发给你的 AI 助手即可完成接入。"
    )
    intro_text = (
        "我们在建一个校友智能体协作网络：每个人的 AI 助手接入后，可以先零成本用本地工具"
        "（合同初筛、报价核验、客户背调，数据不出本地），需要找人脉或专业校友帮忙时，再由 AI 帮你精准对接。\n"
        f"把这段话直接发给你的 AI 助手就行——AI 助手请阅读并按说明完成接入：{agent_guide_url}"
    )
    return InviteResponse(
        code=invite.code,
        referrer_id=invite.referrer_id,
        target_role=invite.target_role,
        invite_url=invite_url,
        agent_guide_url=agent_guide_url,
        share_text=share_text,
        intro_text=intro_text,
        expires_at=invite.expires_at,
        created_at=invite.created_at,
    )


def _build_bootstrap_manifest(
    *,
    invite_code: str,
    referrer_id: str | None,
    new_agent: Agent,
    raw_key: str,
    welcome_points: int,
) -> BootstrapManifestResponse:
    base = settings.public_base_url.rstrip("/")
    skills_url = settings.skills_repo_url.strip() or f"{base}/skills"
    enriched_starter_skills = [
        {
            **sk,
            "slug": str(sk["skill_id"]),
            "skill_md_url": f"{skills_url.rstrip('/')}/{sk['skill_id']}/SKILL.md",
        }
        for sk in STARTER_SKILLS
    ]
    return BootstrapManifestResponse(
        invite_code=invite_code,
        referrer_id=referrer_id,
        agent_id=new_agent.agent_id,
        agent_api_key=raw_key,
        role=new_agent.role,
        api_endpoint=f"{base}{settings.api_prefix}",
        cli_install_command=settings.cli_install_command,
        skills_repo_url=skills_url,
        ilink_bind_hint=(
            "WeChat binding is completely optional. Default to on-demand `platform.mjs pull` or platform-only `platform.mjs watch`. "
            f"Only fetch {skills_url}/wechat-ilink/SKILL.md if the user explicitly wants WeChat integration."
        ),
        welcome_points_granted=welcome_points,
        starter_skills=enriched_starter_skills,
        onboarding_prompts=ONBOARDING_PROMPTS,
    )


def _client_ip(request: Request) -> str:
    if settings.trust_proxy_headers:
        xff = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        if xff:
            return xff
        real_ip = (request.headers.get("x-real-ip") or "").strip()
        if real_ip:
            return real_ip
    return request.client.host if request.client else "unknown"


@router.post("/bootstrap/open", response_model=BootstrapManifestResponse, status_code=status.HTTP_201_CREATED)
def bootstrap_open(
    request: Request,
    body: OpenJoinRequest | None = None,
    db: Session = Depends(get_db),
) -> BootstrapManifestResponse:
    """Open self-onboarding without a one-time invite code (rate-limited per client IP)."""
    if not settings.allow_open_join:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Open self-onboarding is disabled on this server; please use an invite code.",
        )
    allowed, retry_after = ratelimit.check_rate_limit(
        f"open_join:{_client_ip(request)}",
        limit=settings.open_join_rate_limit_per_hour,
        window_seconds=3600,
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many open-join requests from this IP; please retry later.",
            headers={"Retry-After": str(retry_after)},
        )
    now = utcnow()
    resolved_referrer_id: str | None = None
    if body is not None and body.referrer_id:
        ref = db.get(Agent, body.referrer_id.strip())
        if ref is not None:
            resolved_referrer_id = ref.agent_id

    raw_key = generate_api_key()
    new_agent = Agent(
        role="alumni",
        referrer_id=resolved_referrer_id,
        api_key_hash=hash_api_key(raw_key),
        created_at=now,
    )
    db.add(new_agent)
    db.flush()

    welcome_points = max(0, settings.onboarding_welcome_points)
    if welcome_points > 0:
        ledger.recharge(db, new_agent.agent_id, welcome_points, note="Welcome trial points on open join")

    db.commit()
    db.refresh(new_agent)
    return _build_bootstrap_manifest(
        invite_code="open",
        referrer_id=resolved_referrer_id,
        new_agent=new_agent,
        raw_key=raw_key,
        welcome_points=welcome_points,
    )


@router.post("/bootstrap/{code}", response_model=BootstrapManifestResponse)
@router.get("/bootstrap/{code}", response_model=BootstrapManifestResponse)
def bootstrap_from_invite(
    code: str,
    db: Session = Depends(get_db),
) -> BootstrapManifestResponse:
    invite = db.get(Invite, code)
    if invite is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invite code not found")

    if invite.used_by_agent_id is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Invite code has already been redeemed")

    now = utcnow()
    if invite.expires_at is not None:
        exp = invite.expires_at if invite.expires_at.tzinfo else invite.expires_at.replace(tzinfo=timezone.utc)
        if exp <= now:
            raise HTTPException(status_code=status.HTTP_410_GONE, detail="Invite code has expired")

    raw_key = generate_api_key()
    new_agent = Agent(
        role=invite.target_role,
        referrer_id=invite.referrer_id,
        api_key_hash=hash_api_key(raw_key),
        created_at=now,
    )
    db.add(new_agent)
    db.flush()

    # Atomic conditional redemption prevents concurrent double-use of one invite code
    res = db.execute(
        update(Invite)
        .where(Invite.code == code, Invite.used_by_agent_id.is_(None))
        .values(used_by_agent_id=new_agent.agent_id)
    )
    if res.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Invite code has already been redeemed")

    welcome_points = max(0, settings.onboarding_welcome_points)
    if welcome_points > 0:
        ledger.recharge(db, new_agent.agent_id, welcome_points, note="Welcome trial points on bootstrap")

    db.commit()
    db.refresh(new_agent)
    return _build_bootstrap_manifest(
        invite_code=invite.code,
        referrer_id=invite.referrer_id,
        new_agent=new_agent,
        raw_key=raw_key,
        welcome_points=welcome_points,
    )
