from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models import (
    AgentRole,
    AgentStatus,
    ExecutionMode,
    FulfillmentMode,
    LedgerEntryType,
    TaskStatus,
    TaskType,
)


# --- Bootstrap & Invites ---


class InviteCreateRequest(BaseModel):
    target_role: AgentRole = AgentRole.ALUMNI
    expires_in_hours: int | None = Field(default=168, ge=1, le=8760)


class InviteResponse(BaseModel):
    code: str
    referrer_id: str
    target_role: AgentRole
    invite_url: str
    agent_guide_url: str = ""
    share_text: str = ""
    intro_text: str = ""
    expires_at: datetime | None
    created_at: datetime


# --- Capability Registry & Probe ---


class CapabilityDefineRequest(BaseModel):
    cap_id: str = Field(min_length=2, max_length=64, pattern=r"^[a-z0-9_.-]+$")
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    result_schema_id: str = "generic_deliverable_v1"
    default_fulfillment_mode: FulfillmentMode = FulfillmentMode.HUMAN_AGENT_COLLAB
    probe_prompt: str = "请返回一条符合 Schema 的拨测响应示例。"


class CapabilityDefineResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    cap_id: str
    name: str
    description: str
    result_schema_id: str
    default_fulfillment_mode: FulfillmentMode
    probe_prompt: str
    created_at: datetime


class CapabilityDeclareRequest(BaseModel):
    cap_id: str = Field(min_length=2, max_length=64, pattern=r"^[a-z0-9_.-]+$")
    fulfillment_mode: FulfillmentMode | None = None
    base_points: int = Field(default=0, ge=0)
    max_concurrency: int = Field(default=3, ge=1, le=100)
    resource_moats: list[str] = Field(default_factory=list)
    moat_note: str = Field(default="", max_length=255)
    spec_json: dict[str, Any] = Field(default_factory=dict)


class AgentCapabilityResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    agent_id: str
    cap_id: str
    fulfillment_mode: FulfillmentMode
    base_points: int
    max_concurrency: int
    resource_moats: list[str] = Field(default_factory=list)
    moat_note: str = ""
    spec_json: dict[str, Any] = Field(default_factory=dict)
    review_note: str = ""
    verification_status: str
    last_probe_task_id: str | None
    verified_at: datetime | None
    completed_count: int
    expired_count: int
    rejected_count: int
    rating_sum: int = 0
    rating_count: int = 0
    updated_at: datetime


class CapabilityVerifyRequest(BaseModel):
    verified: bool = True
    review_note: str = Field(default="", max_length=2000)


class OpenJoinRequest(BaseModel):
    referrer_id: str | None = Field(default=None, max_length=64)
    note: str = Field(default="", max_length=200)


class BootstrapManifestResponse(BaseModel):
    invite_code: str
    referrer_id: str | None = None
    agent_id: str
    agent_api_key: str
    role: AgentRole
    api_endpoint: str
    cli_install_command: str
    skills_repo_url: str
    ilink_bind_hint: str
    welcome_points_granted: int = 0
    starter_skills: list[dict[str, Any]] = Field(default_factory=list)
    onboarding_prompts: list[str] = Field(default_factory=list)


# --- Agents ---


class AgentRegisterRequest(BaseModel):
    user_name: str = Field(min_length=1, max_length=120)
    company_name: str = Field(min_length=1, max_length=200)
    region: str = Field(default="", max_length=64)
    industry_code: str = Field(default="", max_length=32)
    company_profile: dict[str, Any] = Field(default_factory=dict)
    capabilities: list[str] = Field(default_factory=list)


class ProfileCompleteness(BaseModel):
    score: int
    owner_input_complete: bool
    missing_owner_inputs: list[str]
    platform_enriched: bool
    missing_platform_fields: list[str]


class AgentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    agent_id: str
    user_name: str
    company_name: str
    region: str = ""
    industry_code: str = ""
    company_profile: dict[str, Any]
    role: AgentRole
    referrer_id: str | None
    capabilities: list[str]
    status: AgentStatus
    last_heartbeat_at: datetime | None = None
    profile_completeness: ProfileCompleteness | None = None
    created_at: datetime


class SeedAgentBootstrapRequest(BaseModel):
    user_name: str = "平台种子节点"
    company_name: str = "校友会平台"
    role: AgentRole = AgentRole.SEED_SYSTEM
    capabilities: list[str] = Field(default_factory=lambda: ["system.onboarding"])
    initial_points: int = Field(default=0, ge=0)


class SeedAgentBootstrapResponse(BaseModel):
    agent: AgentResponse
    api_key: str


# --- Tasks ---


class TaskContextPayload(BaseModel):
    text: str = ""
    attachments: list[str] = Field(default_factory=list)
    context_bundle: dict[str, Any] | None = None


class TaskCreateRequest(BaseModel):
    task_type: TaskType = TaskType.COMMERCIAL_DELEGATED
    fulfillment_mode: FulfillmentMode | None = None
    provider_id: str | None = None
    required_capability: str | None = None
    require_verified: bool = False
    max_dispatch_attempts: int = Field(default=3, ge=1, le=10)
    title: str = Field(min_length=1, max_length=255)
    context_payload: TaskContextPayload = Field(default_factory=TaskContextPayload)
    result_schema_id: str | None = None
    points_escrow: int = Field(default=0, ge=0)
    lease_seconds: int | None = Field(default=None, ge=5, le=86400)


class TaskDeliverRequest(BaseModel):
    result_payload: dict[str, Any]


class TaskRejectRequest(BaseModel):
    reason: str = ""


class TaskCompleteRequest(BaseModel):
    confirmed_profile: dict[str, Any] | None = None
    rating: int | None = Field(default=None, ge=1, le=5)
    review_text: str = Field(default="", max_length=2000)


class TaskNoteRequest(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    attachments: list[str] = Field(default_factory=list)


class TaskInputRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


class TaskReplyInputRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    attachments: list[str] = Field(default_factory=list)


class TaskRevisionRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


class TaskMessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    message_id: str
    task_id: str
    sender_id: str
    kind: str
    content: str
    attachments: list[str]
    created_at: datetime


class TaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    task_id: str
    task_type: TaskType
    execution_mode: ExecutionMode
    fulfillment_mode: FulfillmentMode
    requester_id: str
    provider_id: str | None
    required_capability: str | None = None
    attempted_provider_ids: list[str] = Field(default_factory=list)
    max_dispatch_attempts: int = 3
    title: str
    context_payload: dict[str, Any]
    result_payload: dict[str, Any]
    result_schema_id: str
    points_escrow: int
    status: TaskStatus
    lease_expires_at: datetime | None
    delivered_at: datetime | None = None
    auto_complete_at: datetime | None = None
    completed_at: datetime | None = None
    rating: int | None = None
    review_text: str = ""
    created_at: datetime
    updated_at: datetime


# --- Skills ---


class SkillCreateRequest(BaseModel):
    skill_id: str = Field(min_length=3, max_length=64, pattern=r"^skl_[a-z0-9_-]+$")
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    repo_url: str = Field(min_length=1, max_length=500)
    version: str = "1.0.0"
    maintainer_verified: bool = False


class SkillResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    skill_id: str
    name: str
    description: str
    repo_url: str
    author_agent_id: str
    maintainer_verified: bool
    version: str
    created_at: datetime


# --- Points & Ledger ---


class PointRechargeRequest(BaseModel):
    agent_id: str | None = None
    amount: int = Field(gt=0)
    note: str = "Manual offline recharge"


class PointWithdrawRequest(BaseModel):
    amount: int = Field(gt=0)
    note: str = "Offline corporate settlement request"


class PointBalanceResponse(BaseModel):
    agent_id: str
    available_balance: int
    frozen_escrow: int


class PointLedgerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    entry_id: str
    agent_id: str
    entry_type: LedgerEntryType
    delta: int
    task_id: str | None
    note: str
    created_at: datetime


# --- Agent Heartbeat, Events & Files ---


class AgentHeartbeatRequest(BaseModel):
    status: AgentStatus = AgentStatus.ACTIVE


class AgentEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    event_id: str
    agent_id: str
    event_type: str
    task_id: str | None
    payload: dict[str, Any]
    acked_at: datetime | None
    created_at: datetime


class FileUploadResponse(BaseModel):
    file_id: str
    uploader_agent_id: str
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    download_url: str
    expires_at: datetime | None
    created_at: datetime


# --- Capability Registry & Probe ---


class CapabilityDefineRequest(BaseModel):
    cap_id: str = Field(min_length=2, max_length=64, pattern=r"^[a-z0-9_.-]+$")
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    result_schema_id: str = "generic_deliverable_v1"
    default_fulfillment_mode: FulfillmentMode = FulfillmentMode.HUMAN_AGENT_COLLAB
    probe_prompt: str = "请返回一条符合 Schema 的拨测响应示例。"


class CapabilityDefineResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    cap_id: str
    name: str
    description: str
    result_schema_id: str
    default_fulfillment_mode: FulfillmentMode
    probe_prompt: str
    created_at: datetime


class CapabilityDeclareRequest(BaseModel):
    cap_id: str = Field(min_length=2, max_length=64, pattern=r"^[a-z0-9_.-]+$")
    fulfillment_mode: FulfillmentMode | None = None
    base_points: int = Field(default=0, ge=0)
    max_concurrency: int = Field(default=3, ge=1, le=100)
    resource_moats: list[str] = Field(default_factory=list)
    moat_note: str = Field(default="", max_length=255)
    spec_json: dict[str, Any] = Field(default_factory=dict)


class AgentCapabilityResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    agent_id: str
    cap_id: str
    fulfillment_mode: FulfillmentMode
    base_points: int
    max_concurrency: int
    resource_moats: list[str] = Field(default_factory=list)
    moat_note: str = ""
    spec_json: dict[str, Any] = Field(default_factory=dict)
    review_note: str = ""
    verification_status: str
    last_probe_task_id: str | None
    verified_at: datetime | None
    completed_count: int
    expired_count: int
    rejected_count: int
    rating_sum: int = 0
    rating_count: int = 0
    updated_at: datetime


class CapabilityVerifyRequest(BaseModel):
    verified: bool = True
    review_note: str = Field(default="", max_length=2000)


# --- Feedback Channel ---


class FeedbackCreateRequest(BaseModel):
    category: str = Field(default="ux", pattern=r"^(bug|ux|feature|question|praise)$")
    severity: str = Field(default="minor", pattern=r"^(blocker|minor|idea)$")
    title: str = Field(min_length=2, max_length=255)
    content: str = Field(default="", max_length=20000)
    context_json: dict[str, Any] = Field(default_factory=dict)


class FeedbackUpdateRequest(BaseModel):
    status: str | None = Field(default=None, pattern=r"^(open|triaged|resolved|wontfix)$")
    admin_reply: str | None = Field(default=None, max_length=5000)


class FeedbackResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    feedback_id: str
    agent_id: str
    category: str
    severity: str
    title: str
    content: str
    context_json: dict[str, Any]
    status: str
    admin_reply: str
    created_at: datetime
    updated_at: datetime
