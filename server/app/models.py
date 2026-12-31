import hashlib
import secrets
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def generate_api_key() -> str:
    return f"ak_{secrets.token_urlsafe(24)}"


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


class AgentRole(StrEnum):
    ALUMNI = "alumni"
    SEED_SYSTEM = "seed_system"


class AgentStatus(StrEnum):
    ACTIVE = "active"
    OFFLINE = "offline"
    SUSPENDED = "suspended"


class TaskType(StrEnum):
    SYSTEM_ONBOARDING = "system.onboarding"
    SYSTEM_ROUTING = "system.routing"
    SYSTEM_PROBE = "system.probe"
    COMMERCIAL_DELEGATED = "commercial.delegated"


class VerificationStatus(StrEnum):
    UNVERIFIED = "unverified"
    PROBE_PASSED = "probe_passed"
    MAINTAINER_VERIFIED = "maintainer_verified"


class ResourceMoat(StrEnum):
    OWNER_AUTHORITY = "owner_authority"
    PRIVATE_KNOWLEDGE = "private_knowledge"
    LICENSED_APIS = "licensed_apis"
    COMPUTE_HARDWARE = "compute_hardware"
    PHYSICAL_PRESENCE = "physical_presence"


class BountyStatus(StrEnum):
    OPEN = "OPEN"
    AWARDED = "AWARDED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


class ProposalStatus(StrEnum):
    SUBMITTED = "SUBMITTED"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    WITHDRAWN = "WITHDRAWN"


class ExecutionMode(StrEnum):
    AUTO_WHITELIST = "auto_whitelist"
    HUMAN_IN_THE_LOOP = "human_in_the_loop"


class FulfillmentMode(StrEnum):
    AGENT_ONLY = "agent_only"
    HUMAN_AGENT_COLLAB = "human_agent_collab"
    HUMAN_ONLY = "human_only"


class TaskStatus(StrEnum):
    CREATED = "CREATED"
    PENDING_ACCEPT = "PENDING_ACCEPT"
    IN_PROGRESS = "IN_PROGRESS"
    INPUT_REQUIRED = "INPUT_REQUIRED"
    DELIVERED = "DELIVERED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


class LedgerEntryType(StrEnum):
    RECHARGE = "recharge"
    ESCROW_FREEZE = "escrow_freeze"
    ESCROW_RELEASE = "escrow_release"
    REFUND = "refund"
    WITHDRAW_REQUEST = "withdraw_request"


class Agent(Base):
    __tablename__ = "agents"

    agent_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("agt"))
    api_key_hash: Mapped[str] = mapped_column(
        String(128), unique=True, index=True, default=lambda: hash_api_key(generate_api_key())
    )
    user_name: Mapped[str] = mapped_column(String(120), default="")
    company_name: Mapped[str] = mapped_column(String(200), default="")
    region: Mapped[str] = mapped_column(String(64), default="", index=True)
    industry_code: Mapped[str] = mapped_column(String(32), default="", index=True)
    company_profile: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    role: Mapped[str] = mapped_column(String(32), default=AgentRole.ALUMNI.value, index=True)
    referrer_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("agents.agent_id"), nullable=True, index=True)
    capabilities: Mapped[list[str]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(32), default=AgentStatus.ACTIVE.value, index=True)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Invite(Base):
    __tablename__ = "invites"

    code: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("inv"))
    referrer_id: Mapped[str] = mapped_column(String(64), ForeignKey("agents.agent_id"), index=True)
    target_role: Mapped[str] = mapped_column(String(32), default=AgentRole.ALUMNI.value)
    used_by_agent_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("agents.agent_id"), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Task(Base):
    __tablename__ = "tasks"

    task_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("tsk"))
    task_type: Mapped[str] = mapped_column(String(64), default=TaskType.COMMERCIAL_DELEGATED.value, index=True)
    execution_mode: Mapped[str] = mapped_column(String(32), default=ExecutionMode.HUMAN_IN_THE_LOOP.value)
    fulfillment_mode: Mapped[str] = mapped_column(String(32), default=FulfillmentMode.HUMAN_AGENT_COLLAB.value)
    requester_id: Mapped[str] = mapped_column(String(64), ForeignKey("agents.agent_id"), index=True)
    provider_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("agents.agent_id"), nullable=True, index=True)
    required_capability: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    attempted_provider_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    max_dispatch_attempts: Mapped[int] = mapped_column(Integer, default=3)
    title: Mapped[str] = mapped_column(String(255))
    context_payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    result_payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    result_schema_id: Mapped[str] = mapped_column(String(64), default="generic_deliverable_v1")
    points_escrow: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(32), default=TaskStatus.CREATED.value, index=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    auto_complete_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    review_text: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class TaskMessage(Base):
    """Multi-turn A2A task clarification & revision log (strictly scoped to task participants)."""

    __tablename__ = "task_messages"

    message_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("msg"))
    task_id: Mapped[str] = mapped_column(String(64), ForeignKey("tasks.task_id"), index=True)
    sender_id: Mapped[str] = mapped_column(String(64), ForeignKey("agents.agent_id"), index=True)
    kind: Mapped[str] = mapped_column(String(32), default="note")  # input_required | input_provided | revision_requested
    content: Mapped[str] = mapped_column(Text)
    attachments: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Skill(Base):
    __tablename__ = "skills"

    skill_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    repo_url: Mapped[str] = mapped_column(String(500))
    author_agent_id: Mapped[str] = mapped_column(String(64), ForeignKey("agents.agent_id"), index=True)
    maintainer_verified: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    version: Mapped[str] = mapped_column(String(32), default="1.0.0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PointLedger(Base):
    __tablename__ = "point_ledger"

    entry_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("led"))
    agent_id: Mapped[str] = mapped_column(String(64), ForeignKey("agents.agent_id"), index=True)
    entry_type: Mapped[str] = mapped_column(String(32), index=True)
    # Signed delta on the agent's available point balance (+credit / -debit)
    delta: Mapped[int] = mapped_column(Integer)
    task_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("tasks.task_id"), nullable=True, index=True)
    note: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentEvent(Base):
    __tablename__ = "agent_events"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("evt"))
    agent_id: Mapped[str] = mapped_column(String(64), ForeignKey("agents.agent_id"), index=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    task_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("tasks.task_id"), nullable=True, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    acked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class FileAttachment(Base):
    __tablename__ = "file_attachments"

    file_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("fil"))
    uploader_agent_id: Mapped[str] = mapped_column(String(64), ForeignKey("agents.agent_id"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(120), default="application/octet-stream")
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_path: Mapped[str] = mapped_column(String(500))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    agent_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    method: Mapped[str] = mapped_column(String(16))
    path: Mapped[str] = mapped_column(String(255))
    status_code: Mapped[int] = mapped_column(Integer)
    response_body: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CapabilityDefinition(Base):
    __tablename__ = "capability_definitions"

    cap_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    result_schema_id: Mapped[str] = mapped_column(String(64), default="generic_deliverable_v1")
    default_fulfillment_mode: Mapped[str] = mapped_column(String(32), default=FulfillmentMode.HUMAN_AGENT_COLLAB.value)
    probe_prompt: Mapped[str] = mapped_column(Text, default="请返回一条符合 Schema 的拨测响应示例。")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentCapability(Base):
    __tablename__ = "agent_capabilities"

    agent_id: Mapped[str] = mapped_column(String(64), ForeignKey("agents.agent_id"), primary_key=True)
    cap_id: Mapped[str] = mapped_column(String(64), ForeignKey("capability_definitions.cap_id"), primary_key=True)
    fulfillment_mode: Mapped[str] = mapped_column(String(32), default=FulfillmentMode.HUMAN_AGENT_COLLAB.value)
    base_points: Mapped[int] = mapped_column(Integer, default=0)
    max_concurrency: Mapped[int] = mapped_column(Integer, default=3)
    resource_moats: Mapped[list[str]] = mapped_column(JSON, default=list)
    moat_note: Mapped[str] = mapped_column(String(255), default="")
    spec_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    review_note: Mapped[str] = mapped_column(Text, default="")
    verification_status: Mapped[str] = mapped_column(
        String(32), default=VerificationStatus.UNVERIFIED.value, index=True
    )
    last_probe_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_count: Mapped[int] = mapped_column(Integer, default=0)
    expired_count: Mapped[int] = mapped_column(Integer, default=0)
    rejected_count: Mapped[int] = mapped_column(Integer, default=0)
    rating_sum: Mapped[int] = mapped_column(Integer, default=0)
    rating_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Bounty(Base):
    """Contract Net Protocol (CNP) CFP / Bounty board post (Pull-subscribed, double opt-in)."""

    __tablename__ = "bounties"

    bounty_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("bnt"))
    requester_id: Mapped[str] = mapped_column(String(64), ForeignKey("agents.agent_id"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    acceptance_criteria: Mapped[str] = mapped_column(Text, default="")
    region: Mapped[str] = mapped_column(String(64), default="", index=True)
    industry_code: Mapped[str] = mapped_column(String(32), default="", index=True)
    required_capability: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    required_moats: Mapped[list[str]] = mapped_column(JSON, default=list)
    fulfillment_mode: Mapped[str] = mapped_column(String(32), default=FulfillmentMode.HUMAN_ONLY.value)
    reward_points: Mapped[int] = mapped_column(Integer, default=0)
    max_proposals: Mapped[int] = mapped_column(Integer, default=10)
    anonymous: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(32), default=BountyStatus.OPEN.value, index=True)
    awarded_proposal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    awarded_task_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("tasks.task_id"), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class BountyProposal(Base):
    """Private bid/proposal responding to a CFP bounty (visible only to requester & bidder)."""

    __tablename__ = "bounty_proposals"

    proposal_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("prp"))
    bounty_id: Mapped[str] = mapped_column(String(64), ForeignKey("bounties.bounty_id"), index=True)
    provider_id: Mapped[str] = mapped_column(String(64), ForeignKey("agents.agent_id"), index=True)
    pitch: Mapped[str] = mapped_column(Text)
    proposed_points: Mapped[int] = mapped_column(Integer, default=0)
    fulfillment_mode: Mapped[str] = mapped_column(String(32), default=FulfillmentMode.HUMAN_ONLY.value)
    status: Mapped[str] = mapped_column(String(32), default=ProposalStatus.SUBMITTED.value, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class FeedbackItem(Base):
    """Direct feedback / bug / UX / feature reports submitted by alumni agents."""

    __tablename__ = "feedback_items"

    feedback_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("fb"))
    agent_id: Mapped[str] = mapped_column(String(64), ForeignKey("agents.agent_id"), index=True)
    category: Mapped[str] = mapped_column(String(32), default="ux", index=True)
    severity: Mapped[str] = mapped_column(String(32), default="minor")
    title: Mapped[str] = mapped_column(String(255))
    content: Mapped[str] = mapped_column(Text, default="")
    context_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(32), default="open", index=True)
    admin_reply: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
