from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.auth import get_current_agent
from app.database import get_db
from app.models import Agent, Task
from app.schemas import (
    TaskCompleteRequest,
    TaskCreateRequest,
    TaskDeliverRequest,
    TaskInputRequest,
    TaskMessageResponse,
    TaskNoteRequest,
    TaskRejectRequest,
    TaskReplyInputRequest,
    TaskResponse,
    TaskRevisionRequest,
)
from app.services import idempotency, tasks as task_service
from app.services.ledger import InsufficientPointsError
from app.validators import SchemaValidationFailed

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.get("", response_model=list[TaskResponse])
def list_tasks(
    role: str | None = Query(default=None, pattern="^(requester|provider)$"),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> list[TaskResponse]:
    tasks = task_service.list_tasks(db, agent, role_filter=role, status_filter=status_filter, limit=limit)
    return [TaskResponse.model_validate(t) for t in tasks]


@router.post("", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
def create_task(
    body: TaskCreateRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
):
    cached = idempotency.get_cached(db, idempotency_key, agent.agent_id, "POST", "/api/v1/tasks")
    if cached is not None:
        return JSONResponse(status_code=cached.status_code, content=cached.response_body)

    try:
        task = task_service.create_task(
            db,
            requester=agent,
            task_type=body.task_type,
            title=body.title,
            context_payload=body.context_payload.model_dump(),
            provider_id=body.provider_id,
            required_capability=body.required_capability,
            require_verified=body.require_verified,
            max_dispatch_attempts=body.max_dispatch_attempts,
            fulfillment_mode=body.fulfillment_mode,
            result_schema_id=body.result_schema_id,
            points_escrow=body.points_escrow,
            lease_seconds=body.lease_seconds,
        )
    except InsufficientPointsError as exc:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=str(exc)) from exc
    except task_service.TaskError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    resp = TaskResponse.model_validate(task)
    idempotency.store_response(
        db,
        idempotency_key,
        agent.agent_id,
        "POST",
        "/api/v1/tasks",
        status.HTTP_201_CREATED,
        resp.model_dump(mode="json"),
    )
    return resp


@router.get("/poll", response_model=list[TaskResponse])
def poll_tasks(
    limit: int = Query(default=20, ge=1, le=100),
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> list[TaskResponse]:
    tasks = task_service.poll_tasks(db, agent, limit=limit)
    return [TaskResponse.model_validate(t) for t in tasks]


@router.get("/{task_id}", response_model=TaskResponse)
def get_task(
    task_id: str,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> TaskResponse:
    task_service.expire_stale_leases(db)
    task_service.auto_complete_delivered_tasks(db)
    task = db.get(Task, task_id)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    if agent.agent_id not in (task.requester_id, task.provider_id) and agent.role != "seed_system":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to view this task")
    return TaskResponse.model_validate(task)


@router.post("/{task_id}/accept", response_model=TaskResponse)
def accept_task(
    task_id: str,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> TaskResponse:
    try:
        task = task_service.accept_task(db, task_id, agent)
    except task_service.TaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except task_service.TaskPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except task_service.TaskTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return TaskResponse.model_validate(task)


@router.post("/{task_id}/deliver", response_model=TaskResponse)
def deliver_task(
    task_id: str,
    body: TaskDeliverRequest,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> TaskResponse:
    try:
        task = task_service.deliver_task(db, task_id, agent, body.result_payload)
    except task_service.TaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except task_service.TaskPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except task_service.TaskTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except SchemaValidationFailed as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    return TaskResponse.model_validate(task)


@router.post("/{task_id}/complete", response_model=TaskResponse)
def complete_task(
    task_id: str,
    body: TaskCompleteRequest | None = None,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> TaskResponse:
    try:
        task = task_service.complete_task(
            db,
            task_id,
            agent,
            confirmed_profile=body.confirmed_profile if body is not None else None,
            rating=body.rating if body is not None else None,
            review_text=body.review_text if body is not None else "",
        )
    except task_service.TaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except task_service.TaskPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except task_service.TaskTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return TaskResponse.model_validate(task)


@router.post("/{task_id}/reject", response_model=TaskResponse)
def reject_task(
    task_id: str,
    body: TaskRejectRequest = TaskRejectRequest(),
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> TaskResponse:
    try:
        task = task_service.reject_task(db, task_id, agent, reason=body.reason)
    except task_service.TaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except task_service.TaskPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except task_service.TaskTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return TaskResponse.model_validate(task)


@router.post("/{task_id}/cancel", response_model=TaskResponse)
def cancel_task(
    task_id: str,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> TaskResponse:
    try:
        task = task_service.cancel_task(db, task_id, agent)
    except task_service.TaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except task_service.TaskPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except task_service.TaskTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return TaskResponse.model_validate(task)


@router.post("/{task_id}/request-input", response_model=TaskResponse)
def request_input(
    task_id: str,
    body: TaskInputRequest,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> TaskResponse:
    try:
        task = task_service.request_input(db, task_id, agent, body.question)
    except task_service.TaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except task_service.TaskPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except task_service.TaskTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return TaskResponse.model_validate(task)


@router.post("/{task_id}/reply-input", response_model=TaskResponse)
def reply_input(
    task_id: str,
    body: TaskReplyInputRequest,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> TaskResponse:
    try:
        task = task_service.reply_input(db, task_id, agent, body.message, attachments=body.attachments)
    except task_service.TaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except task_service.TaskPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except task_service.TaskTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return TaskResponse.model_validate(task)


@router.post("/{task_id}/request-revision", response_model=TaskResponse)
def request_revision(
    task_id: str,
    body: TaskRevisionRequest,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> TaskResponse:
    try:
        task = task_service.request_revision(db, task_id, agent, body.reason)
    except task_service.TaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except task_service.TaskPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except task_service.TaskTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return TaskResponse.model_validate(task)


@router.get("/{task_id}/messages", response_model=list[TaskMessageResponse])
def list_messages(
    task_id: str,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> list[TaskMessageResponse]:
    try:
        msgs = task_service.list_task_messages(db, task_id, agent)
    except task_service.TaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except task_service.TaskPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    return [TaskMessageResponse.model_validate(m) for m in msgs]


@router.post("/{task_id}/messages", response_model=TaskMessageResponse, status_code=status.HTTP_201_CREATED)
def post_message(
    task_id: str,
    body: TaskNoteRequest,
    agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> TaskMessageResponse:
    try:
        msg = task_service.send_task_message(db, task_id, agent, body.content, attachments=body.attachments)
    except task_service.TaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except task_service.TaskPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except task_service.TaskTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return TaskMessageResponse.model_validate(msg)
