"""Controlled industry taxonomy & deterministic capability alias expansion."""

INDUSTRY_CODES: list[dict[str, str]] = [
    {"code": "C34", "name": "通用设备与机电制造"},
    {"code": "C35", "name": "专用设备与高端装备"},
    {"code": "F51", "name": "批发贸易与供应链"},
    {"code": "I65", "name": "软件与信息技术服务"},
    {"code": "L72", "name": "商务服务（法务/财税/咨询）"},
    {"code": "K70", "name": "金融与股权投资"},
    {"code": "M75", "name": "科技推广与 AI 落地"},
    {"code": "G58", "name": "物流仓储与跨境履约"},
]

CAPABILITY_ALIASES: dict[str, list[str]] = {
    "contract_review": ["合同", "合同审查", "法务", "违约", "协议", "律师"],
    "bidding_assist": ["标书", "投标", "招标", "招投标", "废标"],
    "supply_chain_quote": ["报价", "比价", "bom", "供应链", "机电", "机械", "精密加工", "模具"],
    "customer_due_diligence": ["背调", "客户背调", "供应商背调", "资信", "尽调"],
    "resource_intro": ["人脉", "引荐", "撮合", "渠道", "对接"],
    "business_intelligence": ["商业情报", "市场分析", "竞品", "行业研究", "情报"],
    "media_aigc": ["自媒体", "短视频", "aigc", "文案", "内容生产"],
    "enterprise_ai_consulting": ["ai咨询", "企业ai", "ai落地", "智能体", "agent", "降本增效"],
}


def expand_query_terms(query: str) -> tuple[list[str], set[str]]:
    """Expand a user keyword into raw terms plus canonical capability IDs via alias table."""
    needle = query.strip().lower()
    if not needle:
        return [], set()
    terms = {needle}
    matched_caps: set[str] = set()
    for cap_id, aliases in CAPABILITY_ALIASES.items():
        if needle == cap_id or needle in cap_id or any(needle in a or a in needle for a in aliases):
            matched_caps.add(cap_id)
            terms.add(cap_id)
            for a in aliases:
                terms.add(a)
    return sorted(terms), matched_caps
