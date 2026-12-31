"""Seed Demand Routing Worker (`system.routing`).

Deterministic (zero-LLM baseline) router matching alumni natural-language requests against
the open-source Skills Registry and active peer alumni directory, producing strict
`routing_v1` JSON deliverables with clear privacy disclosure notices.
"""

import argparse
import logging
import os
import time
from typing import Any

import httpx

from seed_agent.adapters.base import ILinkAdapter
from seed_agent.adapters.http_adapters import build_ilink_adapter

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("seed_routing_worker")

CAPABILITY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "contract_review": ("合同", "法务", "违约", "条款", "协议", "律师", "审查", "ip", "知识产权"),
    "bidding_assist": ("标书", "投标", "招标", "资质", "采购文件", "招投标"),
    "customer_due_diligence": ("背调", "背景调查", "客户", "供应商", "资信", "垫资", "账期", "拜访"),
    "resource_intro": ("人脉", "引荐", "撮合", "介绍", "对接", "资源", "客户介绍", "渠道"),
    "supply_chain_quote": ("报价", "比价", "核验", "bom", "供应链", "模具", "精密", "制造", "工厂", "加工"),
}

CONFIDENTIAL_KEYWORDS = ("涉密", "机密", "保密", "底价", "财务明细", "不能外发", "本地跑")


MOAT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "owner_authority": ("律师", "签字", "盖章", "复核", "引荐", "人脉", "拍板", "协同", "顾问"),
    "private_knowledge": ("一手底稿", "历史报价库", "行业底稿", "内部范本", "私有库"),
    "licensed_apis": ("企查查", "天眼查", "海关数据", "付费接口", "企业版"),
    "compute_hardware": ("gpu", "算力", "视频渲染", "comfyui", "本地渲染"),
    "physical_presence": ("现场", "弱电", "施工", "勘察", "线下"),
}


def infer_capabilities(text: str) -> list[str]:
    low = text.lower()
    matched = [cap for cap, kws in CAPABILITY_KEYWORDS.items() if any(kw in low for kw in kws)]
    return matched or ["general_consult"]


def infer_required_moats(text: str) -> list[str]:
    low = text.lower()
    return [moat for moat, kws in MOAT_KEYWORDS.items() if any(kw in low for kw in kws)]


def build_routing_result(
    title: str,
    text: str,
    *,
    requester_id: str,
    skills: list[dict[str, Any]],
    alumni: list[dict[str, Any]],
) -> dict[str, Any]:
    combined = f"{title} {text}"
    low = combined.lower()
    is_confidential = any(kw in low for kw in CONFIDENTIAL_KEYWORDS)
    inferred_caps = infer_capabilities(combined)
    required_moats = infer_required_moats(combined)

    matched_skills: list[dict[str, Any]] = []
    for sk in skills:
        hay = f"{sk.get('skill_id', '')} {sk.get('name', '')} {sk.get('description', '')}".lower()
        score = sum(
            1
            for cap in inferred_caps
            for kw in CAPABILITY_KEYWORDS.get(cap, ())
            if kw in hay
        )
        if score > 0:
            matched_skills.append(
                {
                    "skill_id": sk["skill_id"],
                    "name": sk.get("name", ""),
                    "repo_url": sk.get("repo_url", ""),
                    "maintainer_verified": bool(sk.get("maintainer_verified")),
                    "score": score,
                }
            )
    matched_skills.sort(key=lambda s: (-int(s["maintainer_verified"]), -s["score"]))

    matched_providers: list[dict[str, Any]] = []
    for al in alumni:
        if al.get("agent_id") == requester_id or al.get("status") != "active":
            continue
        caps = [str(c) for c in (al.get("capabilities") or [])]
        overlap = [c for c in caps if c in inferred_caps]
        if overlap:
            matched_providers.append(
                {
                    "agent_id": al["agent_id"],
                    "user_name": al.get("user_name") or "",
                    "company_name": al.get("company_name") or "",
                    "matched_capabilities": overlap,
                    "score": len(overlap),
                }
            )
    matched_providers.sort(key=lambda p: (-p["score"], p["company_name"]))

    if is_confidential and matched_skills:
        recommended_mode = "local_skill"
        suggested_fulfillment = "agent_only"
        privacy_notice = "检测到涉密关键词，建议直接拉取平台审核的开源技能在本地执行，数据不出本地。"
    elif matched_skills and not required_moats:
        recommended_mode = "local_skill"
        suggested_fulfillment = "agent_only"
        privacy_notice = "未检测到稀缺资源护城河缺口（主人背书/私有库/付费接口/专有硬件/现场履约），通用同质任务建议直接本地跑开源技能（0 积分、数据不外发）。"
    elif not matched_providers and matched_skills:
        recommended_mode = "local_skill"
        suggested_fulfillment = "agent_only"
        privacy_notice = "已命中开源技能且暂无在线对口校友，建议先用开源技能在本地运行。"
    else:
        recommended_mode = "remote_delegated"
        suggested_fulfillment = "human_only" if "resource_intro" in inferred_caps else "human_agent_collab"
        privacy_notice = "委托外部校友执行时，发送的上下文资料对服务方完全可见；涉密信息请先脱敏后再发单。"

    return {
        "intent_summary": f"{title.strip() or '需求路由'}（识别能力：{', '.join(inferred_caps)}）",
        "recommended_mode": recommended_mode,
        "suggested_fulfillment_mode": suggested_fulfillment,
        "required_moats": required_moats,
        "matched_skills": matched_skills[:3],
        "matched_providers": matched_providers[:3],
        "privacy_notice": privacy_notice,
    }


class RoutingWorker:
    def __init__(
        self,
        api_endpoint: str,
        api_key: str,
        *,
        ilink_adapter: ILinkAdapter | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.api_endpoint = api_endpoint.rstrip("/")
        self.headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
        self.ilink = ilink_adapter or build_ilink_adapter()
        self._external_client = client

    def _run_with_client(self, client: httpx.Client) -> int:
        processed = 0
        resp = client.get("/tasks/poll")
        resp.raise_for_status()
        tasks = resp.json()
        routing_tasks = [t for t in tasks if t.get("task_type") == "system.routing"]
        if not routing_tasks:
            return 0

        skills = client.get("/skills").json()
        alumni = client.get("/agents", params={"role": "alumni"}).json()

        for task in routing_tasks:
            task_id = task["task_id"]
            if task["status"] in ("CREATED", "PENDING_ACCEPT"):
                acc = client.post(f"/tasks/{task_id}/accept")
                acc.raise_for_status()

            ctx = task.get("context_payload") or {}
            result = build_routing_result(
                task.get("title", ""),
                ctx.get("text", ""),
                requester_id=task["requester_id"],
                skills=skills,
                alumni=alumni,
            )
            deliver = client.post(f"/tasks/{task_id}/deliver", json={"result_payload": result})
            deliver.raise_for_status()

            self.ilink.send_text(
                task["requester_id"],
                (
                    f"需求路由建议：{result['recommended_mode']}\n"
                    f"摘要：{result['intent_summary']}\n"
                    f"提示：{result['privacy_notice']}"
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
        logger.info("Seed Routing Worker started (endpoint=%s)", self.api_endpoint)
        while True:
            try:
                count = self.run_once()
                if count:
                    logger.info("Processed %d routing task(s)", count)
            except Exception:
                logger.exception("Error while polling/processing routing tasks")
            time.sleep(poll_interval)


def main() -> None:
    parser = argparse.ArgumentParser(description="Alumni Platform Seed Routing Worker")
    parser.add_argument(
        "--endpoint",
        default=os.environ.get("PLATFORM_API_ENDPOINT", "http://localhost:8000/api/v1"),
    )
    parser.add_argument("--api-key", default=os.environ.get("SEED_AGENT_API_KEY", ""))
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=float, default=3.0)
    args = parser.parse_args()

    if not args.api_key:
        raise SystemExit("Missing --api-key or SEED_AGENT_API_KEY")

    worker = RoutingWorker(args.endpoint, args.api_key)
    if args.once:
        count = worker.run_once()
        logger.info("Routing run-once complete: processed=%d", count)
    else:
        worker.run_forever(poll_interval=args.interval)


if __name__ == "__main__":
    main()
