"""Seed Onboarding Agent Worker (Dogfooding).

Polls `system.onboarding` tasks from the Thin Central Server via standard HTTP API,
enriches company profiles using BusinessInfoAdapter + WebSearchAdapter (real HTTP via
env vars or deterministic local mocks), runs a deterministic 3-layer industry playbook
diagnosis (AI opportunities + matching open-source local skills + matching peer alumni
+ ready-to-reply 1/2/3 first-task menu), submits strict `onboarding_v1` JSON deliverables,
and notifies the newly onboarded alumni via ILinkAdapter.
"""

import argparse
import logging
import os
import re
import time
from typing import Any

import httpx

from seed_agent.adapters.base import BusinessInfoAdapter, ILinkAdapter, WebSearchAdapter
from seed_agent.adapters.http_adapters import (
    build_business_adapter,
    build_ilink_adapter,
    build_search_adapter,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("seed_onboarding_worker")

INDUSTRY_PLAYBOOKS: list[tuple[str, tuple[str, ...], dict[str, Any]]] = [
    (
        "manufacturing",
        ("制造", "装备", "模具", "工厂", "精密", "自动化", "工业", "汽配", "材料"),
        {
            "ai_opportunities": [
                "采购/委外合同违约金与知识产权条款本地初筛（0 积分、数据不外传）",
                "多供应商 BOM/报价单异常高价项自动核验与议价清单生成",
                "招投标技术标废标项自查与同业精密加工产能/铝件模具撮合",
            ],
            "recommended_capabilities": ["contract_review", "bidding_assist", "supply_chain_quote"],
            "recommended_skill_ids": ["alumni-onboard", "alumni-platform"],
            "option1_title": "用按需模式拉取网络动态，浏览同业可协同节点（0 积分、零常驻）",
            "option1_skill": "alumni-onboard",
        },
    ),
    (
        "trade",
        ("贸易", "跨境", "进出口", "电商", "供应链", "物流", "批发", "零售", "渠道"),
        {
            "ai_opportunities": [
                "新客户/新供应商合作前公开信息整理与账期风险排查",
                "多渠道行情动态跟踪与区域渠道资源撮合",
                "把常用行业能力申明到网络，与同好智能体互通有无",
            ],
            "recommended_capabilities": ["customer_due_diligence", "contract_review", "resource_intro"],
            "recommended_skill_ids": ["alumni-onboard", "alumni-platform"],
            "option1_title": "用按需模式检索相关领域节点，建立首批智能体连接（0 积分）",
            "option1_skill": "alumni-onboard",
        },
    ),
    (
        "software",
        ("软件", "科技", "saas", "互联网", "人工智能", "ai", "信息", "数据", "云", "芯片"),
        {
            "ai_opportunities": [
                "通过智能体网络发现其他把 AI 落到真实业务场景的朋友与工具",
                "将自身独有的本地算力、工作流或行业经验封装为可验真能力",
                "按需连接（pull）或长连接（watch）接入跨节点自动化协同",
            ],
            "recommended_capabilities": ["bidding_assist", "contract_review", "customer_due_diligence"],
            "recommended_skill_ids": ["alumni-onboard", "alumni-platform"],
            "option1_title": "用按需模式浏览节点与能力清单，发现同频 AI 探索者（0 积分）",
            "option1_skill": "alumni-onboard",
        },
    ),
    (
        "professional_services",
        ("律师", "律所", "法务", "财税", "会计", "咨询", "人力", "培训", "金融", "投资"),
        {
            "ai_opportunities": [
                "把专业领域经验沉淀为结构化可验真能力，精准承接人机协同委托",
                "保持本地文档不出设备，只在双方确认后点对点交换联系方式",
                "通过透明口碑与积分托管机制建立跨团队长期协作信任",
            ],
            "recommended_capabilities": ["contract_review", "customer_due_diligence", "resource_intro"],
            "recommended_skill_ids": ["alumni-onboard", "alumni-platform"],
            "option1_title": "先用按需模式查看当前节点与悬赏需求（0 积分、零侵入）",
            "option1_skill": "alumni-onboard",
        },
    ),
]

DEFAULT_PLAYBOOK: dict[str, Any] = {
    "ai_opportunities": [
        "用按需模式（platform.mjs pull）零负担体验智能体协作网络",
        "将你擅长的工具、算力或领域经验申明为可验真能力",
        "按需对接经过验真的同好节点，探索把 AI 变得有用和有趣的场景",
    ],
    "recommended_capabilities": ["contract_review", "customer_due_diligence", "bidding_assist"],
    "recommended_skill_ids": ["alumni-onboard", "alumni-platform"],
    "option1_title": "先运行一次按需拉取（pull），看看网络里有哪些同好与能力（0 积分）",
    "option1_skill": "alumni-onboard",
}


def select_industry_playbook(
    industry_tags: list[str], business_scope: str, company_name: str = ""
) -> tuple[str, dict[str, Any]]:
    tags_hay = " ".join(industry_tags).lower()
    body_hay = f"{company_name} {business_scope}".lower()
    best_name = "general"
    best_playbook = DEFAULT_PLAYBOOK
    best_score = 0
    for name, keywords, playbook in INDUSTRY_PLAYBOOKS:
        score = sum(2 for kw in keywords if kw in tags_hay) + sum(1 for kw in keywords if kw in body_hay)
        if score > best_score:
            best_score = score
            best_name = name
            best_playbook = playbook
    return best_name, best_playbook


def match_peer_alumni(
    alumni_list: list[dict[str, Any]],
    requester_id: str,
    industry_tags: list[str],
    desired_caps: list[str],
    limit: int = 3,
    requester_company: str = "",
) -> list[dict[str, Any]]:
    """Score registered peer alumni deterministically by capability/industry overlap."""
    tag_set = {t.lower() for t in industry_tags}
    cap_set = {c.lower() for c in desired_caps}
    req_comp_norm = requester_company.strip().lower()
    scored: list[tuple[int, dict[str, Any]]] = []

    for alum in alumni_list:
        if alum.get("agent_id") == requester_id or alum.get("status") != "active":
            continue
        alum_comp = str(alum.get("company_name") or "").strip()
        if req_comp_norm and alum_comp.lower() == req_comp_norm:
            continue
        caps = [str(c) for c in (alum.get("capabilities") or [])]
        profile_tags = [str(t) for t in ((alum.get("company_profile") or {}).get("industry_tags") or [])]
        score = sum(2 for c in caps if c.lower() in cap_set) + sum(1 for t in profile_tags if t.lower() in tag_set)
        if score > 0 or caps:
            scored.append(
                (
                    score,
                    {
                        "agent_id": alum["agent_id"],
                        "user_name": alum.get("user_name") or "",
                        "company_name": alum.get("company_name") or "",
                        "capabilities": caps,
                        "score": score,
                    },
                )
            )
    scored.sort(key=lambda x: (-x[0], x[1]["company_name"]))
    return [item for _, item in scored[:limit]]


def build_first_task_menu(
    playbook: dict[str, Any],
    recommended_providers: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    option1 = {
        "option": "1",
        "title": playbook["option1_title"],
        "mode": "local_skill",
        "skill_id": playbook["option1_skill"],
        "estimated_points": 0,
        "privacy_label": "本地只读，零后台常驻",
        "action_hint": "node ~/.alumni-platform/skills/alumni-onboard/platform.mjs agents",
    }
    option2 = {
        "option": "2",
        "title": "申明你愿意对外交流或提供的 AI 能力（可选）",
        "mode": "local_skill",
        "skill_id": "alumni-platform",
        "estimated_points": 0,
        "privacy_label": "仅公开你主动提交的能力标签，绝不公开联系方式",
        "action_hint": "node ~/.alumni-platform/skills/alumni-onboard/platform.mjs cap-list",
    }
    if recommended_providers:
        top = recommended_providers[0]
        label = top.get("company_name") or top.get("user_name") or top["agent_id"]
        option3 = {
            "option": "3",
            "title": f"协同对接对口校友：{label}",
            "mode": "remote_delegated",
            "provider_id": top["agent_id"],
            "estimated_points": 30,
            "privacy_label": "上下文对服务方可见（发单前可脱敏并需你回复确认）",
            "action_hint": f"node ~/.alumni-platform/skills/alumni-onboard/platform.mjs task-create --type commercial.delegated --provider {top['agent_id']} --fulfillment human_agent_collab --title '<需求标题>' --text '<脱敏需求>'",
        }
    else:
        option3 = {
            "option": "3",
            "title": "发布一条脱敏需求，请平台帮我匹配校友资源或技能",
            "mode": "remote_delegated",
            "estimated_points": 0,
            "privacy_label": "需求分诊仅传摘要，涉密请勿上传原文",
            "action_hint": "node ~/.alumni-platform/skills/alumni-onboard/platform.mjs task-create --type system.routing --title '首单需求分诊' --text '<脱敏需求>'",
        }
    return [option1, option2, option3]


class OnboardingWorker:
    def __init__(
        self,
        api_endpoint: str,
        api_key: str,
        *,
        business_adapter: BusinessInfoAdapter | None = None,
        search_adapter: WebSearchAdapter | None = None,
        ilink_adapter: ILinkAdapter | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.api_endpoint = api_endpoint.rstrip("/")
        self.headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
        self.business = business_adapter or build_business_adapter()
        self.search = search_adapter or build_search_adapter()
        self.ilink = ilink_adapter or build_ilink_adapter()
        self._external_client = client

    def build_profile(
        self,
        kickoff_text: str,
        *,
        attachments: list[str] | None = None,
        requester_id: str = "",
        alumni_list: list[dict[str, Any]] | None = None,
        skills_list: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        raw_line = kickoff_text.strip().splitlines()[0] if kickoff_text.strip() else ""
        m_comp = re.search(r"(?:公司(?:名称)?|企业)[：:]\s*([^，,。；;\n]+)", kickoff_text)
        m_user = re.search(r"(?:称呼|姓名|联系人)[：:]\s*([^，,。；;\n]+)", kickoff_text)
        suggested_user_name = m_user.group(1).strip()[:64] if m_user else ""
        company_name = (m_comp.group(1).strip() if m_comp else raw_line)[:100] or "未命名校友企业"
        biz = self.business.lookup_company(company_name)
        hits = self.search.search(biz.company_name, limit=2)
        website = hits[0].url if hits else ""
        wechat_oa = f"{biz.company_name}官方号" if hits else ""

        playbook_key, playbook = select_industry_playbook(
            biz.industry_tags, f"{biz.business_scope} {kickoff_text}", company_name=biz.company_name
        )
        recommended_caps = list(playbook["recommended_capabilities"])

        recommended_providers = match_peer_alumni(
            alumni_list or [],
            requester_id=requester_id,
            industry_tags=biz.industry_tags,
            desired_caps=recommended_caps,
            limit=3,
            requester_company=biz.company_name,
        )

        # Match registered open-source skills first; fall back to playbook IDs
        by_id = {str(s.get("skill_id")): s for s in (skills_list or [])}
        recommended_skills: list[dict[str, Any]] = []
        for sid in playbook["recommended_skill_ids"]:
            if sid in by_id:
                sk = by_id[sid]
                repo_url = str(sk.get("repo_url", "") or "").rstrip("/")
                recommended_skills.append(
                    {
                        "skill_id": sid,
                        "name": sk.get("name", sid),
                        "repo_url": repo_url,
                        "skill_md_url": f"{repo_url}/SKILL.md" if repo_url else "",
                        "maintainer_verified": bool(sk.get("maintainer_verified")),
                    }
                )
            else:
                recommended_skills.append(
                    {"skill_id": sid, "name": sid, "repo_url": "", "skill_md_url": "", "maintainer_verified": False}
                )

        first_task_menu = build_first_task_menu(playbook, recommended_providers)
        evidence_items: list[dict[str, str]] = []
        missing_platform_fields: list[str] = []
        if biz.unified_social_credit_code:
            evidence_items.append(
                {
                    "grade": "E1",
                    "source": "工商信息适配器",
                    "fact": f"信用代码 {biz.unified_social_credit_code}，主营：{biz.business_scope}",
                }
            )
        else:
            missing_platform_fields.append("unified_social_credit_code")
            evidence_items.append(
                {
                    "grade": "E3",
                    "source": "主人自述（工商源未配置外部 API Key）",
                    "fact": f"基于自述初判行业：{' / '.join(biz.industry_tags)}，主营方向：{biz.business_scope}",
                }
            )
        if website:
            evidence_items.append({"grade": "E2", "source": website, "fact": "公开官网/检索落地页线索"})
        if attachments:
            evidence_items.append(
                {"grade": "E2", "source": "用户上传附件", "fact": f"收到 {len(attachments)} 份企业补充材料"}
            )
        if not website:
            missing_platform_fields.append("website")
            evidence_items.append(
                {"grade": "E3", "source": "全网检索", "fact": "暂未抓到公开官网，建议后续由平台补采"}
            )
        redline_notes = [
            "按证据分级纪律：注册资本、社保人数与官网自述客户名单不用于判断企业真实规模或定点合作能力。"
        ]
        attach_note = f"（含 {len(attachments)} 份附件）" if attachments else ""
        credit_note = f"（信用代码 {biz.unified_social_credit_code}）" if biz.unified_social_credit_code else ""
        return {
            "company_name": biz.company_name,
            **({"suggested_user_name": suggested_user_name} if suggested_user_name else {}),
            "unified_social_credit_code": biz.unified_social_credit_code,
            "legal_representative": biz.legal_representative,
            "registered_capital": biz.registered_capital,
            "industry_tags": biz.industry_tags,
            "playbook": playbook_key,
            "main_business": biz.business_scope,
            "website": website,
            "wechat_official_account": wechat_oa,
            "summary": (
                f"{biz.company_name}{attach_note}{credit_note}，"
                f"所属行业：{' / '.join(biz.industry_tags)}，主营：{biz.business_scope}。"
            ),
            "draft_status": "pending_owner_confirmation",
            "evidence_items": evidence_items,
            "redline_notes": redline_notes,
            "missing_platform_fields": missing_platform_fields,
            "ai_opportunities": list(playbook["ai_opportunities"]),
            "recommended_capabilities": recommended_caps,
            "recommended_skills": recommended_skills,
            "recommended_providers": recommended_providers,
            "first_task_menu": first_task_menu,
        }

    def _run_with_client(self, client: httpx.Client) -> int:
        processed = 0
        resp = client.get("/tasks/poll")
        resp.raise_for_status()
        tasks = resp.json()

        alumni_list: list[dict[str, Any]] = []
        skills_list: list[dict[str, Any]] = []
        if any(t.get("task_type") == "system.onboarding" for t in tasks):
            al_resp = client.get("/agents", params={"role": "alumni"})
            if al_resp.status_code == 200:
                alumni_list = al_resp.json()
            sk_resp = client.get("/skills")
            if sk_resp.status_code == 200:
                skills_list = sk_resp.json()

        for task in tasks:
            if task.get("task_type") != "system.onboarding":
                continue
            task_id = task["task_id"]
            status = task["status"]
            logger.info("Processing onboarding task %s (status=%s)", task_id, status)

            if status in ("CREATED", "PENDING_ACCEPT"):
                acc = client.post(f"/tasks/{task_id}/accept")
                acc.raise_for_status()

            ctx = task.get("context_payload") or {}
            profile = self.build_profile(
                ctx.get("text", ""),
                attachments=ctx.get("attachments") or [],
                requester_id=task["requester_id"],
                alumni_list=alumni_list,
                skills_list=skills_list,
            )

            deliver = client.post(
                f"/tasks/{task_id}/deliver",
                json={"result_payload": profile},
            )
            deliver.raise_for_status()

            menu_lines = "\n".join(
                f"  回复 {item['option']}：{item['title']}（{item['estimated_points']} 积分，{item['privacy_label']}）"
                for item in profile["first_task_menu"]
            )
            opp_lines = "\n".join(f"- {x}" for x in profile["ai_opportunities"])
            prov_names = "、".join(
                str(p.get("company_name") or p.get("agent_id")) for p in profile["recommended_providers"]
            )
            self.ilink.send_text(
                task["requester_id"],
                (
                    f"入驻建档已完成！\n"
                    f"企业画像：{profile['summary']}\n"
                    f"AI 切入点建议：\n{opp_lines}\n"
                    + (f"匹配校友：{prov_names}\n" if prov_names else "")
                    + f"直接选一个 3 分钟首单：\n{menu_lines}"
                ),
            )
            processed += 1
        return processed

    def run_once(self) -> int:
        if self._external_client is not None:
            return self._run_with_client(self._external_client)
        with httpx.Client(base_url=self.api_endpoint, headers=self.headers, timeout=15.0) as client:
            return self._run_with_client(client)

    def run_forever(self, poll_interval: float = 3.0) -> None:
        logger.info("Seed Onboarding Worker started (endpoint=%s)", self.api_endpoint)
        while True:
            try:
                count = self.run_once()
                if count:
                    logger.info("Processed %d onboarding task(s)", count)
            except Exception:
                logger.exception("Error while polling/processing onboarding tasks")
            time.sleep(poll_interval)


def main() -> None:
    parser = argparse.ArgumentParser(description="Alumni Platform Seed Onboarding Worker")
    parser.add_argument(
        "--endpoint",
        default=os.environ.get("PLATFORM_API_ENDPOINT", "http://localhost:8000/api/v1"),
    )
    parser.add_argument("--api-key", default=os.environ.get("SEED_AGENT_API_KEY", ""))
    parser.add_argument("--once", action="store_true", help="Poll and process once then exit")
    parser.add_argument("--interval", type=float, default=3.0, help="Polling interval in seconds")
    args = parser.parse_args()

    if not args.api_key:
        raise SystemExit("Missing --api-key or SEED_AGENT_API_KEY")

    worker = OnboardingWorker(args.endpoint, args.api_key)
    if args.once:
        count = worker.run_once()
        logger.info("Run-once complete: processed=%d", count)
    else:
        worker.run_forever(poll_interval=args.interval)


if __name__ == "__main__":
    main()
