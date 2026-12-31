from datetime import timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.auth import get_current_agent
from app.config import settings
from app.database import get_db
from app.models import Agent, Invite, generate_api_key, hash_api_key, utcnow
from app.schemas import BootstrapManifestResponse, InviteCreateRequest, InviteResponse, OpenJoinRequest
from app.services import ledger

router = APIRouter(tags=["bootstrap"])

STARTER_SKILLS: list[dict[str, object]] = [
    {
        "skill_id": "alumni-onboard",
        "name": "校友智能体入驻技能",
        "category": "base",
        "required": True,
        "local_only": True,
        "summary": "向主人索要邀请码、兑换凭证、复用或建立 IM 通道、完成 30 秒建档与首单引导（含零依赖 platform.mjs）",
    },
    {
        "skill_id": "wechat-ilink",
        "name": "微信 iLink 持久通道（无 IM 时按需安装）",
        "category": "conditional",
        "required": False,
        "local_only": True,
        "summary": "仅当本地宿主无内置 IM 通道时使用：扫码绑定个人微信、持久监听与双向收发（含零依赖 ilink.mjs）",
    },
    {
        "skill_id": "alumni-platform",
        "name": "校友平台接入协议",
        "category": "base",
        "required": True,
        "local_only": False,
        "summary": "隐私明示、接发单、心跳在线、API Key 轮换与积分对账规范",
    },
    {
        "skill_id": "onboard-interview",
        "name": "极简入驻采集助手",
        "category": "base",
        "required": True,
        "local_only": True,
        "summary": "将老板随手发的公司名、名片、简介或语音要点整理为标准 Kickoff",
    },
    {
        "skill_id": "first-task-guide",
        "name": "首单破冰引导",
        "category": "base",
        "required": True,
        "local_only": True,
        "summary": "不讲平台术语，用 1/2/3 选项引导老板 3 分钟完成第一个任务并沉淀能力标签",
    },
    {
        "skill_id": "market-intel-grading",
        "name": "证据分级与背调红线",
        "category": "base",
        "required": True,
        "local_only": True,
        "summary": "区分 E1/E2/E3 证据来源，禁用注册资本/社保人数/官网宣传语判断真实规模",
    },
    {
        "skill_id": "skl_contract_check",
        "name": "合同风险初筛（本地）",
        "category": "recommended",
        "required": False,
        "local_only": True,
        "summary": "0 积分、数据不出本地，标出违约金/知识产权/无限责任风险条款",
    },
    {
        "skill_id": "skl_bidding_assist",
        "name": "招投标废标项自查（本地）",
        "category": "recommended",
        "required": False,
        "local_only": True,
        "summary": "0 积分、数据不出本地，检查投标文件常见缺失与废标风险",
    },
    {
        "skill_id": "skl_customer_brief",
        "name": "客户/供应商背调简报（本地）",
        "category": "recommended",
        "required": False,
        "local_only": True,
        "summary": "梳理客户公开线索、风控检查项与首轮拜访提问清单",
    },
    {
        "skill_id": "skl_quote_compare",
        "name": "多供应商报价异常核验（本地）",
        "category": "recommended",
        "required": False,
        "local_only": True,
        "summary": "读取本地 CSV 报价单，自动标记偏高项、计算最低总价与议价重点",
    },
]

ONBOARDING_PROMPTS: list[str] = [
    "直接把公司名、名片或简介发给我，我 30 秒帮你做好行业画像和首单建议。",
    "不用学平台规则：想先零成本试试？丢一份最近要看的合同、标书或供应商报价单过来，数据不出本地。",
    "如果是找人、引荐资源或委托专业校友，我会先向你确认资料可见范围和积分数额。",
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
    slug_map = {
        "skl_contract_check": "contract-check",
        "skl_bidding_assist": "bidding-assist",
        "skl_customer_brief": "customer-brief",
        "skl_quote_compare": "quote-compare",
    }
    enriched_starter_skills = []
    for sk in STARTER_SKILLS:
        sid = str(sk["skill_id"])
        slug = slug_map.get(sid, sid)
        enriched_starter_skills.append(
            {
                **sk,
                "slug": slug,
                "skill_md_url": f"{skills_url.rstrip('/')}/{slug}/SKILL.md",
            }
        )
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
            "If you already operate inside an IM channel (WeChat/WeCom/Feishu/OpenClaw/WorkBuddy), reuse it; "
            f"otherwise fetch {skills_url}/wechat-ilink/SKILL.md and ilink.mjs to bind WeChat via QR code."
        ),
        welcome_points_granted=welcome_points,
        starter_skills=enriched_starter_skills,
        onboarding_prompts=ONBOARDING_PROMPTS,
    )


@router.post("/bootstrap/open", response_model=BootstrapManifestResponse, status_code=status.HTTP_201_CREATED)
def bootstrap_open(
    body: OpenJoinRequest | None = None,
    db: Session = Depends(get_db),
) -> BootstrapManifestResponse:
    """Open self-onboarding without a one-time invite code (optional referrer_id from an AI card)."""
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
