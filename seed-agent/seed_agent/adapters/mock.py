import hashlib
import logging
import os
from typing import Any

from seed_agent.adapters.base import (
    BusinessInfoAdapter,
    BusinessRegistryRecord,
    ILinkAdapter,
    StorageAdapter,
    WebSearchAdapter,
    WebSearchHit,
)

logger = logging.getLogger(__name__)


class MockILinkAdapter(ILinkAdapter):
    """Local development mock for ilink WeChat messaging."""

    def __init__(self) -> None:
        self.sent_messages: list[dict[str, Any]] = []

    def generate_bind_qr(self, agent_id: str) -> str:
        return f"ilink://qr-bind?agent_id={agent_id}&mock=true"

    def send_text(self, target_agent_id: str, message: str) -> dict[str, Any]:
        record = {"target_agent_id": target_agent_id, "message": message}
        self.sent_messages.append(record)
        logger.info("[MockILink -> %s] %s", target_agent_id, message)
        return {"ok": True, "mock": True, **record}


class MockBusinessInfoAdapter(BusinessInfoAdapter):
    """Deterministic mock for Qichacha / Tianyancha corporate lookup."""

    def lookup_company(self, company_name: str) -> BusinessRegistryRecord:
        clean = company_name.strip() or "未知校友企业"
        digest = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:10].upper()

        if any(k in clean for k in ("制造", "精密", "机械", "装备", "模具")):
            tags = ["高端装备", "精密制造", "智能制造"]
            scope = "精密零部件研发制造、工业自动化设备及模具加工"
        elif any(k in clean for k in ("律所", "法律", "法务")):
            tags = ["企业法务", "合规风控", "商事法律"]
            scope = "企业常年法律顾问、合同审查、投融资及知识产权合规"
        elif any(k in clean for k in ("医疗", "生物", "医药")):
            tags = ["生物医药", "医疗器械"]
            scope = "医疗器械研发生产及健康科技服务"
        else:
            tags = ["企业服务", "科技咨询"]
            scope = "数字化转型咨询、软件开发及供应链协同服务"

        prod_mode = os.environ.get("SEED_PRODUCTION_MODE", "").lower() in ("1", "true", "yes")
        return BusinessRegistryRecord(
            company_name=clean,
            unified_social_credit_code="" if prod_mode else f"91310000{digest}",
            legal_representative="" if prod_mode else "张明（Mock）",
            registered_capital="" if prod_mode else "1000万元人民币",
            industry_tags=tags,
            business_scope=scope,
        )


class MockWebSearchAdapter(WebSearchAdapter):
    """Deterministic mock for public web search enrichment."""

    def search(self, query: str, limit: int = 5) -> list[WebSearchHit]:
        if os.environ.get("SEED_PRODUCTION_MODE", "").lower() in ("1", "true", "yes"):
            return []
        slug = hashlib.md5(query.encode("utf-8")).hexdigest()[:6]
        return [
            WebSearchHit(
                title=f"{query} - 官方网站",
                url=f"https://www.company-{slug}.example.com",
                snippet=f"{query} 专注行业核心产品与定制化企业服务，服务多家龙头客户。",
            ),
            WebSearchHit(
                title=f"{query} 官方微信公众号",
                url=f"https://mp.weixin.qq.com/s/mock-{slug}",
                snippet="最新产品发布与行业案例分享。",
            ),
        ][:limit]


class MockStorageAdapter(StorageAdapter):
    """In-memory mock for OSS / COS / S3 object storage."""

    def __init__(self, base_url: str = "https://mock-oss.local/alumni-platform") -> None:
        self.base_url = base_url.rstrip("/")
        self.objects: dict[str, bytes] = {}

    def upload_bytes(self, object_key: str, content: bytes, content_type: str = "application/octet-stream") -> str:
        key = object_key.lstrip("/")
        self.objects[key] = content
        return f"{self.base_url}/{key}"
