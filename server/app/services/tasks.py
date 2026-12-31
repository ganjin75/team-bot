from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import (
    Agent,
    AgentRole,
    AgentStatus,
    CapabilityDefinition,
    ExecutionMode,
    FulfillmentMode,
    Task,
    TaskMessage,
    TaskStatus,
    TaskType,
    utcnow,
)
from app.redis_client import redis_coordinator
from app.services import bundles as bundle_service
from app.services import capabilities as cap_service
from app.services import events, ledger
from app.services.profiles import compute_profile_completeness
from app.validators import SCHEMAS, SchemaValidationFailed, validate_payload


class TaskError(ValueError):
    """Base error for task state machine failures."""


class TaskNotFoundError(TaskError):
    pass


class TaskPermissionError(TaskError):
    pass


class TaskTransitionError(TaskError):
    pass


def _ensure_aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _find_seed_agent_for_capability(db: Session, capability: str) -> Agent | None:
    candidates = db.scalars(
        select(Agent).where(
            Agent.role == AgentRole.SEED_SYSTEM.value,
            Agent.status == AgentStatus.ACTIVE.value,
        )
    ).all()
    for agent in candidates:
        if capability in (agent.capabilities or []):
            return agent
    return None


def _try_redispatch(db: Session, task: Task, current: datetime, *, reason: str) -> bool:
    """Try assigning a task to the next eligible online provider; return True if reassigned."""
    if task.task_type != TaskType.COMMERCIAL_DELEGATED.value or not task.required_capability:
        return False
    attempted = list(task.attempted_provider_ids or [])
    if len(attempted) >= task.max_dispatch_attempts:
        return False

    prev_provider = task.provider_id
    next_cand = cap_service.select_best_provider(
        db,
        task.required_capability,
        requester_id=task.requester_id,
        exclude_ids=set(attempted),
        now=current,
    )
    if next_cand is None:
        return False

    next_id = next_cand["agent_id"]
    attempted.append(next_id)
    task.provider_id = next_id
    task.attempted_provider_ids = attempted
    task.status = TaskStatus.PENDING_ACCEPT.value
    task.lease_expires_at = current + timedelta(seconds=settings.commercial_lease_seconds)
    task.updated_at = current

    events.emit_event(
        db,
        task.requester_id,
        "task.redispatched",
        task_id=task.task_id,
        payload={
            "title": task.title,
            "previous_provider_id": prev_provider,
            "next_provider_id": next_id,
            "reason": reason,
            "attempt": len(attempted),
        },
        now=current,
    )
    events.emit_event(
        db,
        next_id,
        "task.assigned",
        task_id=task.task_id,
        payload={
            "title": task.title,
            "task_type": task.task_type,
            "requester_id": task.requester_id,
            "required_capability": task.required_capability,
            "fulfillment_mode": task.fulfillment_mode,
            "points_escrow": task.points_escrow,
            "redispatched": True,
        },
        now=current,
    )
    redis_coordinator.set_lease(task.task_id, settings.commercial_lease_seconds, next_id)
    redis_coordinator.notify_task(next_id, task.task_id)
    return True


def expire_stale_leases(db: Session, now: datetime | None = None) -> list[Task]:
    """Expire stale leases; auto re-dispatch PENDING_ACCEPT capability tasks before refunding."""
    current = _ensure_aware(now or utcnow())
    assert current is not None

    active_lease_statuses = (
        TaskStatus.CREATED.value,
        TaskStatus.PENDING_ACCEPT.value,
        TaskStatus.IN_PROGRESS.value,
    )
    candidates = db.scalars(
        select(Task).where(
            Task.status.in_(active_lease_statuses),
            Task.lease_expires_at.is_not(None),
        )
    ).all()

    expired: list[Task] = []
    dirty = False
    for task in candidates:
        lease_end = _ensure_aware(task.lease_expires_at)
        if lease_end is None or lease_end > current:
            continue

        was_pending = task.status == TaskStatus.PENDING_ACCEPT.value
        old_provider = task.provider_id
        if old_provider and task.required_capability:
            cap_service.record_capability_outcome(db, old_provider, task.required_capability, "expired")

        if was_pending and _try_redispatch(db, task, current, reason="lease_timeout"):
            dirty = True
            if old_provider:
                events.emit_event(
                    db,
                    old_provider,
                    "task.expired",
                    task_id=task.task_id,
                    payload={"title": task.title, "redispatched": True},
                    now=current,
                )
            continue

        task.status = TaskStatus.EXPIRED.value
        task.updated_at = current
        if task.points_escrow > 0:
            ledger.refund_escrow(
                db,
                requester_id=task.requester_id,
                task_id=task.task_id,
                amount=task.points_escrow,
                note=f"Auto-refund on lease expiration for task {task.task_id}",
            )
        events.emit_event(
            db,
            task.requester_id,
            "task.expired",
            task_id=task.task_id,
            payload={"title": task.title, "refunded_points": task.points_escrow},
            now=current,
        )
        if old_provider:
            events.emit_event(
                db,
                old_provider,
                "task.expired",
                task_id=task.task_id,
                payload={"title": task.title},
                now=current,
            )
        redis_coordinator.clear_lease(task.task_id)
        expired.append(task)
        dirty = True

    if dirty:
        db.commit()
    return expired


def auto_complete_delivered_tasks(db: Session, now: datetime | None = None) -> list[Task]:
    """Auto-complete DELIVERED tasks whose acceptance window has elapsed and release escrow."""
    current = _ensure_aware(now or utcnow())
    assert current is not None

    candidates = db.scalars(
        select(Task).where(
            Task.status == TaskStatus.DELIVERED.value,
            Task.auto_complete_at.is_not(None),
            Task.task_type != TaskType.SYSTEM_ONBOARDING.value,
        )
    ).all()

    completed: list[Task] = []
    for task in candidates:
        due = _ensure_aware(task.auto_complete_at)
        if due is not None and due <= current:
            task.status = TaskStatus.COMPLETED.value
            task.completed_at = current
            task.updated_at = current
            if task.points_escrow > 0 and task.provider_id:
                ledger.release_escrow(db, task.provider_id, task.task_id, task.points_escrow)
            cap_service.record_capability_outcome(db, task.provider_id, task.required_capability, "completed")
            payload = {
                "title": task.title,
                "points_released": task.points_escrow,
                "auto_completed": True,
            }
            events.emit_event(db, task.requester_id, "task.completed", task_id=task.task_id, payload=payload, now=current)
            if task.provider_id:
                events.emit_event(db, task.provider_id, "task.completed", task_id=task.task_id, payload=payload, now=current)
            completed.append(task)

    if completed:
        db.commit()
    return completed


def create_task(
    db: Session,
    requester: Agent,
    *,
    task_type: TaskType,
    title: str,
    context_payload: dict[str, Any],
    provider_id: str | None = None,
    required_capability: str | None = None,
    require_verified: bool = False,
    max_dispatch_attempts: int = 3,
    fulfillment_mode: FulfillmentMode | None = None,
    result_schema_id: str | None = None,
    points_escrow: int = 0,
    lease_seconds: int | None = None,
) -> Task:
    now = utcnow()
    cap_def = db.get(CapabilityDefinition, required_capability) if required_capability else None

    if task_type == TaskType.SYSTEM_ONBOARDING:
        execution_mode = ExecutionMode.AUTO_WHITELIST
        resolved_fulfillment = fulfillment_mode or FulfillmentMode.AGENT_ONLY
        schema_id = result_schema_id or "onboarding_v1"
        ttl = lease_seconds or settings.onboarding_lease_seconds
        if provider_id is None:
            seed = _find_seed_agent_for_capability(db, "system.onboarding")
            if seed is not None:
                provider_id = seed.agent_id
    elif task_type == TaskType.SYSTEM_ROUTING:
        execution_mode = ExecutionMode.AUTO_WHITELIST
        resolved_fulfillment = fulfillment_mode or FulfillmentMode.AGENT_ONLY
        schema_id = result_schema_id or "routing_v1"
        ttl = lease_seconds or settings.routing_lease_seconds
        if provider_id is None:
            seed = _find_seed_agent_for_capability(db, "system.routing")
            if seed is not None:
                provider_id = seed.agent_id
    elif task_type == TaskType.SYSTEM_PROBE:
        execution_mode = ExecutionMode.AUTO_WHITELIST
        resolved_fulfillment = fulfillment_mode or FulfillmentMode.AGENT_ONLY
        schema_id = result_schema_id or (cap_def.result_schema_id if cap_def else "generic_deliverable_v1")
        ttl = lease_seconds or settings.probe_lease_seconds
        points_escrow = 0
        if provider_id is None:
            raise TaskError("system.probe task requires target provider_id")
    else:
        execution_mode = ExecutionMode.HUMAN_IN_THE_LOOP
        default_mode = FulfillmentMode(cap_def.default_fulfillment_mode) if cap_def else FulfillmentMode.HUMAN_AGENT_COLLAB
        resolved_fulfillment = fulfillment_mode or default_mode
        schema_id = result_schema_id or (cap_def.result_schema_id if cap_def else "generic_deliverable_v1")
        ttl = lease_seconds or settings.commercial_lease_seconds

        # Deterministic auto-dispatch by required_capability when no explicit provider is given
        if provider_id is None and required_capability:
            best = cap_service.select_best_provider(
                db,
                required_capability,
                requester_id=requester.agent_id,
                require_verified=require_verified,
                now=now,
            )
            if best is None:
                raise TaskError(f"No eligible online provider found for capability '{required_capability}'")
            provider_id = best["agent_id"]

    if schema_id not in SCHEMAS:
        raise TaskError(f"Unknown result_schema_id '{schema_id}'")

    normalized_context = dict(context_payload)
    if normalized_context.get("context_bundle") is not None:
        try:
            normalized_context["context_bundle"] = bundle_service.validate_and_enrich_bundle(
                db,
                normalized_context["context_bundle"],
                default_entry_doc="TASK.md",
            )
        except bundle_service.BundleValidationError as exc:
            raise TaskError(f"Invalid context_bundle: {exc}") from exc

    if (
        task_type == TaskType.COMMERCIAL_DELEGATED
        and provider_id == requester.agent_id
        and points_escrow > 0
    ):
        raise TaskError("Cannot create a paid commercial task assigned to yourself")

    if provider_id is not None:
        provider = db.get(Agent, provider_id)
        if provider is None:
            raise TaskError(f"Provider agent '{provider_id}' not found")
        if provider.status != AgentStatus.ACTIVE.value:
            raise TaskError(f"Provider agent '{provider_id}' is not active")

    initial_status = TaskStatus.PENDING_ACCEPT.value if provider_id else TaskStatus.CREATED.value
    attempted = [provider_id] if provider_id else []

    task = Task(
        task_type=task_type.value,
        execution_mode=execution_mode.value,
        fulfillment_mode=resolved_fulfillment.value,
        requester_id=requester.agent_id,
        provider_id=provider_id,
        required_capability=required_capability,
        attempted_provider_ids=attempted,
        max_dispatch_attempts=max(1, max_dispatch_attempts),
        title=title,
        context_payload=normalized_context,
        result_payload={},
        result_schema_id=schema_id,
        points_escrow=points_escrow,
        status=initial_status,
        lease_expires_at=now + timedelta(seconds=ttl),
        created_at=now,
        updated_at=now,
    )
    db.add(task)
    db.flush()

    if points_escrow > 0:
        ledger.freeze_escrow(db, requester.agent_id, task.task_id, points_escrow)

    if provider_id:
        events.emit_event(
            db,
            provider_id,
            "task.assigned",
            task_id=task.task_id,
            payload={
                "title": task.title,
                "task_type": task.task_type,
                "requester_id": requester.agent_id,
                "required_capability": task.required_capability,
                "fulfillment_mode": task.fulfillment_mode,
                "points_escrow": task.points_escrow,
            },
            now=now,
        )

    db.commit()
    db.refresh(task)

    if provider_id:
        redis_coordinator.set_lease(task.task_id, ttl, provider_id)
        redis_coordinator.notify_task(provider_id, task.task_id)

    return task


def poll_tasks(db: Session, agent: Agent, limit: int = 20) -> list[Task]:
    expire_stale_leases(db)
    auto_complete_delivered_tasks(db)

    conditions = [
        (Task.provider_id == agent.agent_id)
        & Task.status.in_((TaskStatus.PENDING_ACCEPT.value, TaskStatus.IN_PROGRESS.value))
    ]
    # Also surface INPUT_REQUIRED tasks assigned to the requester so their local Harness wakes up
    conditions.append(
        (Task.requester_id == agent.agent_id) & (Task.status == TaskStatus.INPUT_REQUIRED.value)
    )
    if agent.role == AgentRole.SEED_SYSTEM.value:
        caps = set(agent.capabilities or [])
        unassigned_types = []
        if "system.onboarding" in caps:
            unassigned_types.append(TaskType.SYSTEM_ONBOARDING.value)
        if "system.routing" in caps:
            unassigned_types.append(TaskType.SYSTEM_ROUTING.value)
        if unassigned_types:
            conditions.append(
                (Task.provider_id.is_(None))
                & (Task.task_type.in_(unassigned_types))
                & (Task.status == TaskStatus.CREATED.value)
            )

    stmt = (
        select(Task)
        .where(or_(*conditions))
        .order_by(Task.created_at.asc())
        .limit(limit)
    )
    return list(db.scalars(stmt).all())


def list_tasks(
    db: Session,
    agent: Agent,
    *,
    role_filter: str | None = None,
    status_filter: str | None = None,
    limit: int = 50,
) -> list[Task]:
    expire_stale_leases(db)
    auto_complete_delivered_tasks(db)

    if role_filter == "requester":
        stmt = select(Task).where(Task.requester_id == agent.agent_id)
    elif role_filter == "provider":
        stmt = select(Task).where(Task.provider_id == agent.agent_id)
    else:
        stmt = select(Task).where(
            or_(Task.requester_id == agent.agent_id, Task.provider_id == agent.agent_id)
        )
    if status_filter:
        stmt = stmt.where(Task.status == status_filter)
    stmt = stmt.order_by(Task.created_at.desc()).limit(limit)
    return list(db.scalars(stmt).all())


def accept_task(db: Session, task_id: str, agent: Agent) -> Task:
    expire_stale_leases(db)
    task = db.get(Task, task_id)
    if task is None:
        raise TaskNotFoundError(f"Task '{task_id}' not found")

    if task.status == TaskStatus.EXPIRED.value:
        raise TaskTransitionError(f"Task '{task_id}' has expired")

    if task.status == TaskStatus.CREATED.value:
        if (
            task.task_type in (TaskType.SYSTEM_ONBOARDING.value, TaskType.SYSTEM_ROUTING.value)
            and agent.role != AgentRole.SEED_SYSTEM.value
        ):
            raise TaskPermissionError("Only seed_system agents can accept system tasks")
        task.provider_id = agent.agent_id
    elif task.status == TaskStatus.PENDING_ACCEPT.value:
        if task.provider_id != agent.agent_id:
            raise TaskPermissionError("Task is assigned to another provider")
    else:
        raise TaskTransitionError(f"Cannot accept task in status '{task.status}'")

    ttl = (
        settings.onboarding_lease_seconds
        if task.task_type in (TaskType.SYSTEM_ONBOARDING.value, TaskType.SYSTEM_ROUTING.value, TaskType.SYSTEM_PROBE.value)
        else settings.commercial_lease_seconds
    )
    now = utcnow()
    task.status = TaskStatus.IN_PROGRESS.value
    task.lease_expires_at = now + timedelta(seconds=ttl)
    task.updated_at = now

    events.emit_event(
        db,
        task.requester_id,
        "task.accepted",
        task_id=task.task_id,
        payload={"title": task.title, "provider_id": agent.agent_id},
        now=now,
    )
    db.commit()
    db.refresh(task)

    redis_coordinator.set_lease(task.task_id, ttl, agent.agent_id)
    return task


def reject_task(db: Session, task_id: str, agent: Agent, reason: str = "") -> Task:
    """Assigned provider declines a PENDING_ACCEPT task -> auto re-dispatch or refund."""
    expire_stale_leases(db)
    task = db.get(Task, task_id)
    if task is None:
        raise TaskNotFoundError(f"Task '{task_id}' not found")
    if task.provider_id != agent.agent_id:
        raise TaskPermissionError("Only the assigned provider can reject this task")
    if task.status != TaskStatus.PENDING_ACCEPT.value:
        raise TaskTransitionError(f"Cannot reject task in status '{task.status}' (must be PENDING_ACCEPT)")

    now = utcnow()
    cap_service.record_capability_outcome(db, agent.agent_id, task.required_capability, "rejected")
    if _try_redispatch(db, task, now, reason=reason or "provider_rejected"):
        db.commit()
        db.refresh(task)
        return task

    task.status = TaskStatus.EXPIRED.value
    task.lease_expires_at = None
    task.updated_at = now
    if task.points_escrow > 0:
        ledger.refund_escrow(
            db,
            requester_id=task.requester_id,
            task_id=task.task_id,
            amount=task.points_escrow,
            note=f"Refund after rejection and exhausted dispatch pool for task {task.task_id}",
        )
    events.emit_event(
        db,
        task.requester_id,
        "task.expired",
        task_id=task.task_id,
        payload={"title": task.title, "refunded_points": task.points_escrow, "reason": "no_more_providers"},
        now=now,
    )
    db.commit()
    db.refresh(task)
    redis_coordinator.clear_lease(task.task_id)
    return task



def deliver_task(db: Session, task_id: str, agent: Agent, result_payload: dict[str, Any]) -> Task:
    expire_stale_leases(db)
    task = db.get(Task, task_id)
    if task is None:
        raise TaskNotFoundError(f"Task '{task_id}' not found")

    if task.provider_id != agent.agent_id:
        raise TaskPermissionError("Only the assigned provider can deliver this task")

    allowed_statuses = {TaskStatus.IN_PROGRESS.value}
    if task.execution_mode == ExecutionMode.AUTO_WHITELIST.value:
        allowed_statuses.add(TaskStatus.PENDING_ACCEPT.value)

    if task.status not in allowed_statuses:
        raise TaskTransitionError(f"Cannot deliver task in status '{task.status}'")

    # Strict JSON Schema validation before persisting
    validate_payload(task.result_schema_id, result_payload)

    normalized_result = dict(result_payload)
    if normalized_result.get("result_bundle") is not None:
        try:
            normalized_result["result_bundle"] = bundle_service.validate_and_enrich_bundle(
                db,
                normalized_result["result_bundle"],
                default_entry_doc="RESULT.md",
            )
        except bundle_service.BundleValidationError as exc:
            raise SchemaValidationFailed(task.result_schema_id, [f"result_bundle: {exc}"]) from exc

    now = utcnow()
    task.result_payload = normalized_result
    task.lease_expires_at = None
    task.delivered_at = now
    task.updated_at = now

    if task.task_type == TaskType.SYSTEM_PROBE.value:
        task.status = TaskStatus.COMPLETED.value
        task.completed_at = now
        cap_service.mark_probe_passed(db, agent.agent_id, task.required_capability, task.task_id, now)
        events.emit_event(
            db,
            agent.agent_id,
            "capability.probe_passed",
            task_id=task.task_id,
            payload={"cap_id": task.required_capability, "schema_id": task.result_schema_id},
            now=now,
        )
    elif task.task_type == TaskType.SYSTEM_ONBOARDING.value:
        # Hold onboarding deliverables as a draft until the owner confirms (never overwrite public directory silently)
        draft_payload = dict(result_payload)
        draft_payload.setdefault("draft_status", "pending_owner_confirmation")
        task.result_payload = draft_payload
        task.status = TaskStatus.DELIVERED.value
        task.auto_complete_at = None
        requester = db.get(Agent, task.requester_id)
        completeness = compute_profile_completeness(requester) if requester is not None else {
            "missing_owner_inputs": ["user_name", "company_name"],
            "missing_platform_fields": [],
        }
        missing_owner = list(completeness["missing_owner_inputs"])
        if draft_payload.get("company_name") and "company_name" in missing_owner:
            missing_owner.remove("company_name")
        events.emit_event(
            db,
            task.requester_id,
            "onboarding.draft_ready",
            task_id=task.task_id,
            payload={
                "company_name": draft_payload.get("company_name"),
                "summary": draft_payload.get("summary"),
                "playbook": draft_payload.get("playbook", "general"),
                "industry_tags": draft_payload.get("industry_tags", []),
                "main_business": draft_payload.get("main_business", ""),
                "evidence_items": draft_payload.get("evidence_items", []),
                "redline_notes": draft_payload.get("redline_notes", []),
                "missing_owner_inputs": missing_owner,
                "missing_platform_fields": draft_payload.get("missing_platform_fields", []),
                "ai_opportunities": draft_payload.get("ai_opportunities", []),
                "recommended_capabilities": draft_payload.get("recommended_capabilities", []),
                "recommended_skills": draft_payload.get("recommended_skills", []),
                "recommended_providers": draft_payload.get("recommended_providers", []),
                "first_task_menu": draft_payload.get("first_task_menu", []),
            },
            now=now,
        )
    else:
        task.status = TaskStatus.DELIVERED.value
        task.auto_complete_at = now + timedelta(seconds=settings.delivered_auto_complete_seconds)
        events.emit_event(
            db,
            task.requester_id,
            "task.delivered",
            task_id=task.task_id,
            payload={
                "title": task.title,
                "task_type": task.task_type,
                "provider_id": agent.agent_id,
                "summary": result_payload.get("summary") or result_payload.get("intent_summary", ""),
                "auto_complete_at": task.auto_complete_at.isoformat(),
            },
            now=now,
        )

    db.commit()
    db.refresh(task)
    redis_coordinator.clear_lease(task.task_id)
    return task



def complete_task(
    db: Session,
    task_id: str,
    agent: Agent,
    *,
    confirmed_profile: dict[str, Any] | None = None,
    rating: int | None = None,
    review_text: str = "",
) -> Task:
    task = db.get(Task, task_id)
    if task is None:
        raise TaskNotFoundError(f"Task '{task_id}' not found")

    can_complete = task.requester_id == agent.agent_id or (
        task.execution_mode == ExecutionMode.AUTO_WHITELIST.value
        and agent.role == AgentRole.SEED_SYSTEM.value
    )
    if not can_complete:
        raise TaskPermissionError("Only the requester can complete this task")

    if task.status != TaskStatus.DELIVERED.value:
        raise TaskTransitionError(f"Cannot complete task in status '{task.status}' (must be DELIVERED)")

    now = utcnow()
    task.status = TaskStatus.COMPLETED.value
    task.completed_at = now
    task.updated_at = now
    if rating is not None:
        task.rating = int(rating)
    if review_text:
        task.review_text = review_text.strip()[:2000]

    if task.task_type == TaskType.SYSTEM_ONBOARDING.value:
        requester = db.get(Agent, task.requester_id)
        overrides = confirmed_profile or {}
        final_profile = dict(task.result_payload or {})
        extra_profile = overrides.get("company_profile_overrides")
        if isinstance(extra_profile, dict):
            final_profile.update(extra_profile)
        final_profile["draft_status"] = "confirmed"
        final_profile["confirmed_at"] = now.isoformat()
        task.result_payload = final_profile
        if requester is not None:
            if overrides.get("user_name"):
                requester.user_name = str(overrides["user_name"]).strip()[:120]
            if overrides.get("company_name"):
                old_comp = str(final_profile.get("company_name") or "").strip()
                new_comp = str(overrides["company_name"]).strip()[:200]
                final_profile["company_name"] = new_comp
                if old_comp and old_comp != new_comp and isinstance(final_profile.get("summary"), str):
                    final_profile["summary"] = final_profile["summary"].replace(old_comp, new_comp, 1)
            if overrides.get("region"):
                requester.region = str(overrides["region"]).strip()[:64]
            elif final_profile.get("city"):
                requester.region = str(final_profile["city"]).strip()[:64]
            if overrides.get("industry_code"):
                requester.industry_code = str(overrides["industry_code"]).strip()[:32]
            requester.company_name = str(final_profile.get("company_name") or requester.company_name)
            requester.company_profile = final_profile
            if isinstance(overrides.get("capabilities"), list) and overrides["capabilities"]:
                requester.capabilities = [str(c).strip() for c in overrides["capabilities"] if str(c).strip()]
        events.emit_event(
            db,
            task.requester_id,
            "onboarding.completed",
            task_id=task.task_id,
            payload={
                "company_name": final_profile.get("company_name"),
                "summary": final_profile.get("summary"),
                "playbook": final_profile.get("playbook", "general"),
                "ai_opportunities": final_profile.get("ai_opportunities", []),
                "recommended_capabilities": final_profile.get("recommended_capabilities", []),
                "recommended_skills": final_profile.get("recommended_skills", []),
                "recommended_providers": final_profile.get("recommended_providers", []),
                "first_task_menu": final_profile.get("first_task_menu", []),
            },
            now=now,
        )

    if task.points_escrow > 0 and task.provider_id:
        ledger.release_escrow(db, task.provider_id, task.task_id, task.points_escrow)
    cap_service.record_capability_outcome(db, task.provider_id, task.required_capability, "completed")
    cap_service.record_capability_rating(db, task.provider_id, task.required_capability, rating)

    payload = {
        "title": task.title,
        "points_released": task.points_escrow,
        "auto_completed": False,
        **({"rating": int(rating)} if rating is not None else {}),
        **({"review_text": task.review_text} if task.review_text else {}),
    }
    events.emit_event(db, task.requester_id, "task.completed", task_id=task.task_id, payload=payload, now=now)
    if task.provider_id:
        events.emit_event(db, task.provider_id, "task.completed", task_id=task.task_id, payload=payload, now=now)

    db.commit()
    db.refresh(task)
    return task


def cancel_task(db: Session, task_id: str, agent: Agent) -> Task:
    expire_stale_leases(db)
    task = db.get(Task, task_id)
    if task is None:
        raise TaskNotFoundError(f"Task '{task_id}' not found")

    if agent.agent_id not in (task.requester_id, task.provider_id):
        raise TaskPermissionError("Only requester or assigned provider can cancel this task")

    if task.status not in (TaskStatus.CREATED.value, TaskStatus.PENDING_ACCEPT.value):
        raise TaskTransitionError(f"Cannot cancel task in status '{task.status}'")

    now = utcnow()
    task.status = TaskStatus.CANCELLED.value
    task.lease_expires_at = None
    task.updated_at = now

    if task.points_escrow > 0:
        ledger.refund_escrow(
            db,
            requester_id=task.requester_id,
            task_id=task.task_id,
            amount=task.points_escrow,
            note=f"Refund on cancellation of task {task.task_id} by {agent.agent_id}",
        )

    payload = {"title": task.title, "cancelled_by": agent.agent_id, "refunded_points": task.points_escrow}
    events.emit_event(db, task.requester_id, "task.cancelled", task_id=task.task_id, payload=payload, now=now)
    if task.provider_id and task.provider_id != agent.agent_id:
        events.emit_event(db, task.provider_id, "task.cancelled", task_id=task.task_id, payload=payload, now=now)

    db.commit()
    db.refresh(task)
    redis_coordinator.clear_lease(task.task_id)
    return task


def request_input(db: Session, task_id: str, agent: Agent, question: str) -> Task:
    """A2A INPUT_REQUIRED: provider pauses an IN_PROGRESS task to request clarification/files."""
    expire_stale_leases(db)
    task = db.get(Task, task_id)
    if task is None:
        raise TaskNotFoundError(f"Task '{task_id}' not found")
    if task.provider_id != agent.agent_id:
        raise TaskPermissionError("Only the assigned provider can request input")
    if task.status != TaskStatus.IN_PROGRESS.value:
        raise TaskTransitionError(f"Cannot request input in status '{task.status}' (must be IN_PROGRESS)")

    now = utcnow()
    task.status = TaskStatus.INPUT_REQUIRED.value
    # Pause lease expiration while waiting for requester reply
    task.lease_expires_at = None
    task.updated_at = now
    msg = TaskMessage(
        task_id=task.task_id,
        sender_id=agent.agent_id,
        kind="input_required",
        content=question.strip(),
        attachments=[],
        created_at=now,
    )
    db.add(msg)
    events.emit_event(
        db,
        task.requester_id,
        "task.input_required",
        task_id=task.task_id,
        payload={"title": task.title, "provider_id": agent.agent_id, "question": question.strip()},
        now=now,
    )
    db.commit()
    db.refresh(task)
    redis_coordinator.clear_lease(task.task_id)
    return task


def reply_input(
    db: Session,
    task_id: str,
    agent: Agent,
    message: str,
    attachments: list[str] | None = None,
) -> Task:
    """A2A resume: requester answers an INPUT_REQUIRED task and resumes IN_PROGRESS."""
    task = db.get(Task, task_id)
    if task is None:
        raise TaskNotFoundError(f"Task '{task_id}' not found")
    if task.requester_id != agent.agent_id:
        raise TaskPermissionError("Only the requester can reply to input-required tasks")
    if task.status != TaskStatus.INPUT_REQUIRED.value:
        raise TaskTransitionError(f"Cannot reply input in status '{task.status}' (must be INPUT_REQUIRED)")

    now = utcnow()
    ttl = (
        settings.onboarding_lease_seconds
        if task.task_type in (TaskType.SYSTEM_ONBOARDING.value, TaskType.SYSTEM_ROUTING.value, TaskType.SYSTEM_PROBE.value)
        else settings.commercial_lease_seconds
    )
    task.status = TaskStatus.IN_PROGRESS.value
    task.lease_expires_at = now + timedelta(seconds=ttl)
    task.updated_at = now
    att = [str(a) for a in (attachments or []) if str(a).strip()]
    msg = TaskMessage(
        task_id=task.task_id,
        sender_id=agent.agent_id,
        kind="input_provided",
        content=message.strip(),
        attachments=att,
        created_at=now,
    )
    db.add(msg)
    if task.provider_id:
        events.emit_event(
            db,
            task.provider_id,
            "task.input_provided",
            task_id=task.task_id,
            payload={"title": task.title, "requester_id": agent.agent_id, "message": message.strip(), "attachments": att},
            now=now,
        )
    db.commit()
    db.refresh(task)
    if task.provider_id:
        redis_coordinator.set_lease(task.task_id, ttl, task.provider_id)
    return task


def request_revision(db: Session, task_id: str, agent: Agent, reason: str) -> Task:
    """Requester sends a DELIVERED task back to IN_PROGRESS for revision (keeps escrow frozen)."""
    task = db.get(Task, task_id)
    if task is None:
        raise TaskNotFoundError(f"Task '{task_id}' not found")
    if task.requester_id != agent.agent_id:
        raise TaskPermissionError("Only the requester can request revision")
    if task.status != TaskStatus.DELIVERED.value:
        raise TaskTransitionError(f"Cannot request revision in status '{task.status}' (must be DELIVERED)")

    now = utcnow()
    ttl = settings.commercial_lease_seconds
    task.status = TaskStatus.IN_PROGRESS.value
    task.auto_complete_at = None
    task.lease_expires_at = now + timedelta(seconds=ttl)
    task.updated_at = now
    msg = TaskMessage(
        task_id=task.task_id,
        sender_id=agent.agent_id,
        kind="revision_requested",
        content=reason.strip(),
        attachments=[],
        created_at=now,
    )
    db.add(msg)
    if task.provider_id:
        events.emit_event(
            db,
            task.provider_id,
            "task.revision_requested",
            task_id=task.task_id,
            payload={"title": task.title, "requester_id": agent.agent_id, "reason": reason.strip()},
            now=now,
        )
    db.commit()
    db.refresh(task)
    if task.provider_id:
        redis_coordinator.set_lease(task.task_id, ttl, task.provider_id)
    return task


def list_task_messages(db: Session, task_id: str, agent: Agent) -> list[TaskMessage]:
    task = db.get(Task, task_id)
    if task is None:
        raise TaskNotFoundError(f"Task '{task_id}' not found")
    if agent.agent_id not in (task.requester_id, task.provider_id) and agent.role != AgentRole.SEED_SYSTEM.value:
        raise TaskPermissionError("Not authorized to view task messages")
    stmt = (
        select(TaskMessage)
        .where(TaskMessage.task_id == task_id)
        .order_by(TaskMessage.created_at.asc())
    )
    return list(db.scalars(stmt).all())


def send_task_message(
    db: Session,
    task_id: str,
    agent: Agent,
    content: str,
    *,
    attachments: list[str] | None = None,
) -> TaskMessage:
    """Participant-only private note channel (e.g. post-deal contact exchange during IN_PROGRESS/DELIVERED)."""
    task = db.get(Task, task_id)
    if task is None:
        raise TaskNotFoundError(f"Task '{task_id}' not found")
    if agent.agent_id not in (task.requester_id, task.provider_id):
        raise TaskPermissionError("Only task participants can send private task messages")
    if task.status not in (
        TaskStatus.IN_PROGRESS.value,
        TaskStatus.INPUT_REQUIRED.value,
        TaskStatus.DELIVERED.value,
    ):
        raise TaskTransitionError(
            f"Private task messages are only allowed after task acceptance (current status: '{task.status}')"
        )
    now = utcnow()
    msg = TaskMessage(
        task_id=task.task_id,
        sender_id=agent.agent_id,
        kind="note",
        content=content.strip(),
        attachments=list(attachments or []),
        created_at=now,
    )
    db.add(msg)
    peer_id = task.provider_id if agent.agent_id == task.requester_id else task.requester_id
    if peer_id:
        events.emit_event(
            db,
            peer_id,
            "task.message",
            task_id=task.task_id,
            payload={
                "title": task.title,
                "sender_id": agent.agent_id,
                "content": msg.content,
                "attachments": msg.attachments,
            },
            now=now,
        )
    db.commit()
    db.refresh(msg)
    return msg
