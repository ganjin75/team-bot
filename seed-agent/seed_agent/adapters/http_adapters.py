"""HTTP Adapters for real external integrations, with env-based factory fallback to mocks."""

import logging
import os
from typing import Any

import httpx

from seed_agent.adapters.base import (
    BusinessInfoAdapter,
    BusinessRegistryRecord,
    ILinkAdapter,
    WebSearchAdapter,
    WebSearchHit,
)
from seed_agent.adapters.mock import (
    MockBusinessInfoAdapter,
    MockILinkAdapter,
    MockWebSearchAdapter,
)

logger = logging.getLogger(__name__)


class HttpILinkAdapter(ILinkAdapter):
    """Real HTTP webhook adapter compatible with WeChat iLink report gateways."""

    def __init__(
        self,
        webhook_url: str,
        token: str = "",
        *,
        bind_url_template: str = "ilink://qr-bind?agent_id={agent_id}",
        timeout: float = 15.0,
    ) -> None:
        self.webhook_url = webhook_url.rstrip("/")
        self.token = token
        self.bind_url_template = bind_url_template
        self.timeout = timeout

    def generate_bind_qr(self, agent_id: str) -> str:
        return self.bind_url_template.format(agent_id=agent_id)

    def send_text(self, target_agent_id: str, message: str, *, idempotency_key: str | None = None) -> dict[str, Any]:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        payload = {"target_agent_id": target_agent_id, "content": message}
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(self.webhook_url, headers=headers, json=payload)
            resp.raise_for_status()
            return resp.json() if resp.content else {"ok": True}


class EnvBusinessInfoAdapter(BusinessInfoAdapter):
    """Configurable HTTP corporate registry adapter (Qichacha/Tianyancha proxy compatible)."""

    def __init__(self, endpoint: str, api_key: str = "", timeout: float = 15.0) -> None:
        self.endpoint = endpoint
        self.api_key = api_key
        self.timeout = timeout

    def lookup_company(self, company_name: str) -> BusinessRegistryRecord:
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.get(self.endpoint, params={"name": company_name}, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        return BusinessRegistryRecord(
            company_name=str(data.get("company_name") or company_name),
            unified_social_credit_code=str(data.get("unified_social_credit_code") or ""),
            legal_representative=str(data.get("legal_representative") or ""),
            registered_capital=str(data.get("registered_capital") or ""),
            industry_tags=[str(x) for x in (data.get("industry_tags") or ["企业服务"])],
            business_scope=str(data.get("business_scope") or ""),
        )


class EnvWebSearchAdapter(WebSearchAdapter):
    """Configurable HTTP web search adapter."""

    def __init__(self, endpoint: str, api_key: str = "", timeout: float = 15.0) -> None:
        self.endpoint = endpoint
        self.api_key = api_key
        self.timeout = timeout

    def search(self, query: str, limit: int = 5) -> list[WebSearchHit]:
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.get(self.endpoint, params={"q": query, "limit": limit}, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        items = data.get("results") if isinstance(data, dict) else data
        hits: list[WebSearchHit] = []
        for item in (items or [])[:limit]:
            hits.append(
                WebSearchHit(
                    title=str(item.get("title") or ""),
                    url=str(item.get("url") or ""),
                    snippet=str(item.get("snippet") or ""),
                )
            )
        return hits


def build_ilink_adapter() -> ILinkAdapter:
    url = os.environ.get("ILINK_WEBHOOK_URL", "").strip()
    if url:
        return HttpILinkAdapter(
            webhook_url=url,
            token=os.environ.get("ILINK_WEBHOOK_TOKEN", "").strip(),
        )
    return MockILinkAdapter()


def build_business_adapter() -> BusinessInfoAdapter:
    url = os.environ.get("BUSINESS_API_ENDPOINT", "").strip()
    if url:
        return EnvBusinessInfoAdapter(
            endpoint=url,
            api_key=os.environ.get("BUSINESS_API_KEY", "").strip(),
        )
    return MockBusinessInfoAdapter()


def build_search_adapter() -> WebSearchAdapter:
    url = os.environ.get("SEARCH_API_ENDPOINT", "").strip()
    if url:
        return EnvWebSearchAdapter(
            endpoint=url,
            api_key=os.environ.get("SEARCH_API_KEY", "").strip(),
        )
    return MockWebSearchAdapter()
