import logging
from typing import Any

from redis import Redis
from redis.exceptions import RedisError

from app.config import settings

logger = logging.getLogger(__name__)


class RedisCoordinator:
    """Thin Redis wrapper for task lease tracking and queue notifications.

    Gracefully degrades when Redis is unavailable (e.g., unit tests without Redis),
    keeping PostgreSQL/SQLite as the source of truth.
    """

    def __init__(self, url: str) -> None:
        self._url = url
        self._client: Redis | None = None

    def _get_client(self) -> Redis | None:
        if self._client is None:
            try:
                self._client = Redis.from_url(self._url, decode_responses=True, socket_connect_timeout=1)
                self._client.ping()
            except RedisError:
                self._client = None
        return self._client

    def set_lease(self, task_id: str, ttl_seconds: int, agent_id: str) -> None:
        client = self._get_client()
        if client is None:
            return
        try:
            client.setex(f"task:lease:{task_id}", max(1, ttl_seconds), agent_id)
        except RedisError as exc:
            logger.debug("Redis set_lease ignored: %s", exc)

    def clear_lease(self, task_id: str) -> None:
        client = self._get_client()
        if client is None:
            return
        try:
            client.delete(f"task:lease:{task_id}")
        except RedisError as exc:
            logger.debug("Redis clear_lease ignored: %s", exc)

    def notify_task(self, target_agent_id: str, task_id: str) -> None:
        client = self._get_client()
        if client is None:
            return
        try:
            client.lpush(f"agent:inbox:{target_agent_id}", task_id)
            client.ltrim(f"agent:inbox:{target_agent_id}", 0, 99)
        except RedisError as exc:
            logger.debug("Redis notify_task ignored: %s", exc)

    def ping(self) -> bool:
        client = self._get_client()
        if client is None:
            return False
        try:
            return bool(client.ping())
        except RedisError:
            return False


redis_coordinator = RedisCoordinator(settings.redis_url)
