from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


@dataclass(slots=True)
class BusinessRegistryRecord:
    company_name: str
    unified_social_credit_code: str
    legal_representative: str
    registered_capital: str
    industry_tags: list[str]
    business_scope: str


@dataclass(slots=True)
class WebSearchHit:
    title: str
    url: str
    snippet: str


class ILinkAdapter(ABC):
    """Abstract adapter for WeChat ilink protocol messaging & QR binding."""

    @abstractmethod
    def generate_bind_qr(self, agent_id: str) -> str:
        """Return a QR code URL / payload for binding a WeChat account via ilink."""

    @abstractmethod
    def send_text(self, target_agent_id: str, message: str) -> dict[str, Any]:
        """Send a plain-text WeChat message to the user bound to target_agent_id."""


class BusinessInfoAdapter(ABC):
    """Abstract adapter for paid corporate registry APIs (e.g., Qichacha / Tianyancha)."""

    @abstractmethod
    def lookup_company(self, company_name: str) -> BusinessRegistryRecord:
        """Query official enterprise registration info by company name."""


class WebSearchAdapter(ABC):
    """Abstract adapter for paid web search APIs (official website, WeChat OA, news)."""

    @abstractmethod
    def search(self, query: str, limit: int = 5) -> list[WebSearchHit]:
        """Search public web pages for company profile enrichment."""


class StorageAdapter(ABC):
    """Abstract adapter for OSS / COS / S3 attachment relay with lifecycle expiration."""

    @abstractmethod
    def upload_bytes(self, object_key: str, content: bytes, content_type: str = "application/octet-stream") -> str:
        """Upload binary attachment and return a pre-signed or public URL."""
