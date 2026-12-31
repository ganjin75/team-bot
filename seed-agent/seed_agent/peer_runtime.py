"""Peer Alumni Local Runtime.

Runs on an alumnus's local Harness (Antigravity / Codex / WorkBuddy).
Polls the Thin Central Server event inbox (`/events/poll`), formats crisp Chinese
notifications for the owner's personal WeChat via `ILinkAdapter`, sends heartbeats,
and acks processed events so messages are never duplicated.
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
logger = logging.getLogger("peer_runtime")

MODE_LABELS = {
    "agent_only": "纯智能体执行",
    "human_agent_collab": "人机协同交付",
    "human_only": "纯人工办理",
}


def format_event_message(event: dict[str, Any]) -> str:
    etype = event.get("event_type", "")
    tid = event.get("task_id") or "-"
    p = event.get("payload") or {}

    if etype == "task.assigned":
        mode = MODE_LABELS.get(str(p.get("fulfillment_mode", "")), str(p.get("fulfillment_mode", "")))
        return (
            f"【新任务待确认接单】\n"
            f"标题：{p.get('title', '-')}\n"
            f"任务ID：{tid}\n"
            f"交付形态：{mode}\n"
            f"托管积分：{p.get('points_escrow', 0)}\n"
            f"请确认是否接受：platform task accept {tid}"
        )
    if etype == "task.accepted":
        return f"【任务已接单】{p.get('title', tid)}（服务方 {p.get('provider_id', '-')} 正在处理）"
    if etype == "task.delivered":
        return (
            f"【任务已交付，待验收】\n"
            f"标题：{p.get('title', '-')}\n"
            f"任务ID：{tid}\n"
            f"摘要：{p.get('summary', '')}\n"
            f"确认验收并划转积分：platform task complete {tid}"
        )
    if etype == "onboarding.draft_ready":
        provs = p.get("recommended_providers") or []
        prov_text = "、".join(str(x.get("company_name") or x.get("agent_id")) for x in provs) or "暂无"
        ev_items = p.get("evidence_items") or []
        ev_text = "\n".join(f"• [{e.get('grade', 'E3')}] {e.get('source', '')}：{e.get('fact', '')}" for e in ev_items)
        missing_owner = p.get("missing_owner_inputs") or []
        missing_plat = p.get("missing_platform_fields") or []
        parts = [
            "【入驻建档草稿已生成，尚未公开入库】",
            f"企业：{p.get('company_name', '-')}",
            f"行业标签：{' / '.join(p.get('industry_tags') or []) or '待补采'}",
            f"主营业务：{p.get('main_business', '待补采')}",
        ]
        if ev_text:
            parts.append(f"采集证据分级：\n{ev_text}")
        if missing_owner:
            parts.append(f"仅需你确认/补充：{'、'.join(missing_owner)}（不填表，其他信息由平台自动采）")
        if missing_plat:
            parts.append(f"待平台自动补采字段：{'、'.join(missing_plat)}")
        parts.append(f"推荐校友：{prov_text}")
        parts.append(f"核对无误请回复“确认”一次落库（若有偏差直接说一句改哪里）：platform task complete {tid}")
        return "\n".join(parts)
    if etype == "onboarding.completed":
        provs = p.get("recommended_providers") or []
        prov_text = "、".join(str(x.get("company_name") or x.get("agent_id")) for x in provs) or "暂无"
        caps = "、".join(str(x) for x in (p.get("recommended_capabilities") or [])) or "无"
        opps = p.get("ai_opportunities") or []
        opp_text = "\n".join(f"• {o}" for o in opps) if opps else ""
        menu = p.get("first_task_menu") or []
        menu_text = "\n".join(
            f"回复 {m.get('option')}：{m.get('title')}（{m.get('estimated_points', 0)} 积分，{m.get('privacy_label', '')}）"
            for m in menu
        )
        parts = [
            "【入驻建档完成】",
            f"企业：{p.get('company_name', '-')}",
            f"画像：{p.get('summary', '')}",
        ]
        if opp_text:
            parts.append(f"AI 切入点：\n{opp_text}")
        parts.append(f"推荐能力：{caps}")
        parts.append(f"推荐校友：{prov_text}")
        if menu_text:
            parts.append(f"现在可以直接选一个 3 分钟首单：\n{menu_text}")
        parts.append("对了，其他校友遇到哪类问题最适合来找你？回复一句话，我帮你挂到校友能力榜。")
        return "\n".join(parts)
    if etype == "task.completed":
        suffix = "（超时自动验收）" if p.get("auto_completed") else ""
        return (
            f"【任务已完成结算】{suffix}\n"
            f"标题：{p.get('title', '-')}\n"
            f"释放积分：{p.get('points_released', 0)}"
        )
    if etype == "task.cancelled":
        return (
            f"【任务已取消】\n"
            f"标题：{p.get('title', '-')}\n"
            f"退回积分：{p.get('refunded_points', 0)}"
        )
    if etype == "task.expired":
        return (
            f"【任务租约超时已过期】\n"
            f"标题：{p.get('title', '-')}\n"
            f"退回积分：{p.get('refunded_points', 0)}"
        )
    if etype == "task.redispatched":
        return (
            f"【任务已自动改派】\n"
            f"标题：{p.get('title', '-')}\n"
            f"原服务方：{p.get('previous_provider_id', '-')}（原因：{p.get('reason', '-')}）\n"
            f"新服务方：{p.get('next_provider_id', '-')}（第 {p.get('attempt', '?')} 次派单）"
        )
    if etype == "task.input_required":
        return (
            f"【任务需要补充资料】\n"
            f"标题：{p.get('title', '-')}\n"
            f"任务ID：{tid}\n"
            f"服务方提问：{p.get('question', '')}\n"
            f"请补充回复：platform task reply {tid} --text \"...\""
        )
    if etype == "task.input_provided":
        return (
            f"【需求方已补充资料，任务继续】\n"
            f"标题：{p.get('title', '-')}\n"
            f"任务ID：{tid}\n"
            f"补充说明：{p.get('message', '')}"
        )
    if etype == "task.revision_requested":
        return (
            f"【任务退回修改】\n"
            f"标题：{p.get('title', '-')}\n"
            f"任务ID：{tid}\n"
            f"修改意见：{p.get('reason', '')}"
        )
    if etype == "bounty.proposal_received":
        return (
            f"【悬赏收到新揭榜提案】\n"
            f"标题：{p.get('title', '-')}\n"
            f"悬赏ID：{p.get('bounty_id', '-')}\n"
            f"报价：{p.get('proposed_points', 0)} 积分\n"
            f"说明：{p.get('pitch', '')}"
        )
    if etype == "bounty.awarded":
        return (
            f"【恭喜中标！已转为正式托管任务】\n"
            f"标题：{p.get('title', '-')}\n"
            f"任务ID：{tid}\n"
            f"托管积分：{p.get('points_escrow', 0)}"
        )
    if etype == "capability.probe_passed":
        return (
            f"【能力拨测已通过】\n"
            f"能力：{p.get('cap_id', '-')}\n"
            f"Schema：{p.get('schema_id', '-')}\n"
            f"状态已升级为 probe_passed，可参与自动派单。"
        )
    return f"【平台事件 {etype}】task={tid} payload={p}"


def format_digest_message(digest: dict[str, Any]) -> str | None:
    """Collapse multiple actionable events into ONE numbered owner-decision card; return None if only silent noise."""
    action_count = int(digest.get("action_count") or 0)
    if action_count <= 0:
        return None

    lines = [f"【今日待拍板清单（共 {action_count} 项）】"]
    idx = 1
    for ev in digest.get("needs_owner_accept") or []:
        p = ev.get("payload") or {}
        lines.append(f"{idx}. [待接单] {p.get('title', ev.get('task_id'))}（积分 {p.get('points_escrow', 0)}，task={ev.get('task_id')}）")
        idx += 1
    for ev in digest.get("needs_owner_input") or []:
        p = ev.get("payload") or {}
        lines.append(f"{idx}. [待补料] {p.get('title', ev.get('task_id'))}：{p.get('question', '')}（task={ev.get('task_id')}）")
        idx += 1
    for ev in digest.get("needs_owner_review") or []:
        p = ev.get("payload") or {}
        label = "待验收" if ev.get("event_type") == "task.delivered" else "退回修改"
        lines.append(f"{idx}. [{label}] {p.get('title', ev.get('task_id'))}（task={ev.get('task_id')}）")
        idx += 1
    for ev in digest.get("needs_onboarding_confirm") or []:
        p = ev.get("payload") or {}
        lines.append(f"{idx}. [建档草稿待确认] {p.get('company_name', '-') }（task={ev.get('task_id')}）")
        idx += 1
    for ev in digest.get("needs_bounty_selection") or []:
        p = ev.get("payload") or {}
        lines.append(f"{idx}. [悬赏待选标] {p.get('title', '-')}（报价 {p.get('proposed_points', 0)} 积分，bounty={p.get('bounty_id')}）")
        idx += 1

    silent_count = int(digest.get("silent_count") or 0)
    if silent_count > 0:
        lines.append(f"（另有 {silent_count} 条过程动态已静默归档，不打扰）")
    lines.append("可一次回复编号决策（例：“1接 2补 3过”）。")
    return "\n".join(lines)


class PeerAgentRuntime:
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
        hb = client.post("/agents/heartbeat", json={"status": "active"})
        hb.raise_for_status()
        me = hb.json()

        ev_resp = client.get("/events/poll", params={"limit": 50})
        ev_resp.raise_for_status()
        events = ev_resp.json()

        handled = 0
        for ev in events:
            msg = format_event_message(ev)
            try:
                self.ilink.send_text(me["agent_id"], msg, idempotency_key=ev["event_id"])  # type: ignore[call-arg]
            except TypeError:
                self.ilink.send_text(me["agent_id"], msg)
            ack = client.post(f"/events/{ev['event_id']}/ack")
            ack.raise_for_status()
            handled += 1
        return handled

    def _run_digest_with_client(self, client: httpx.Client) -> dict[str, int]:
        hb = client.post("/agents/heartbeat", json={"status": "active"})
        hb.raise_for_status()
        me = hb.json()

        resp = client.get("/events/digest", params={"limit": 100})
        resp.raise_for_status()
        digest = resp.json()

        msg = format_digest_message(digest)
        sent = 0
        if msg:
            idem = f"digest-{(digest.get('event_ids') or ['none'])[0]}-{digest.get('total_unacked', 0)}"
            try:
                self.ilink.send_text(me["agent_id"], msg, idempotency_key=idem)  # type: ignore[call-arg]
            except TypeError:
                self.ilink.send_text(me["agent_id"], msg)
            sent = 1

        acked = 0
        for eid in digest.get("event_ids") or []:
            client.post(f"/events/{eid}/ack").raise_for_status()
            acked += 1
        return {"sent": sent, "acked": acked, "action_count": int(digest.get("action_count") or 0)}

    def run_digest_once(self) -> dict[str, int]:
        if self._external_client is not None:
            return self._run_digest_with_client(self._external_client)
        with httpx.Client(base_url=self.api_endpoint, headers=self.headers, timeout=15.0) as client:
            return self._run_digest_with_client(client)

    def run_once(self) -> int:
        if self._external_client is not None:
            return self._run_with_client(self._external_client)
        with httpx.Client(base_url=self.api_endpoint, headers=self.headers, timeout=15.0) as client:
            return self._run_with_client(client)

    def run_forever(self, poll_interval: float = 3.0) -> None:
        logger.info("Peer Agent Runtime started (endpoint=%s)", self.api_endpoint)
        while True:
            try:
                count = self.run_once()
                if count:
                    logger.info("Delivered & acked %d event(s)", count)
            except Exception:
                logger.exception("Error in peer runtime loop")
            time.sleep(poll_interval)


def main() -> None:
    parser = argparse.ArgumentParser(description="Peer Alumni Agent Local Runtime")
    parser.add_argument(
        "--endpoint",
        default=os.environ.get("PLATFORM_API_ENDPOINT", "http://localhost:8000/api/v1"),
    )
    parser.add_argument("--api-key", default=os.environ.get("ALUMNI_AGENT_API_KEY", ""))
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--digest", action="store_true", help="Collapse actionable events into one batch approval card")
    parser.add_argument("--interval", type=float, default=3.0)
    args = parser.parse_args()

    if not args.api_key:
        raise SystemExit("Missing --api-key or ALUMNI_AGENT_API_KEY")

    runtime = PeerAgentRuntime(args.endpoint, args.api_key)
    if args.digest:
        res = runtime.run_digest_once()
        logger.info("Peer digest complete: %s", res)
    elif args.once:
        count = runtime.run_once()
        logger.info("Peer run-once complete: handled=%d", count)
    else:
        runtime.run_forever(poll_interval=args.interval)


if __name__ == "__main__":
    main()
