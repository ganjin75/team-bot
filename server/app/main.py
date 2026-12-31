import asyncio
import contextlib
import logging
import secrets
import time
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import settings
from app.database import Base, SessionLocal, engine, get_db
from app.redis_client import redis_coordinator
from app.routers import admin, agents, bootstrap, bounties, capabilities, events, feedback, files, points, skills, tasks
from app.services.files import cleanup_expired_files
from app.services.skills_manifest import build_skills_manifest, resolve_skills_root
from app.services.tasks import auto_complete_delivered_tasks, expire_stale_leases

logger = logging.getLogger(__name__)


async def _lease_reaper_loop() -> None:
    while True:
        try:
            with SessionLocal() as db:
                expired = expire_stale_leases(db)
                auto_done = auto_complete_delivered_tasks(db)
                removed_files = cleanup_expired_files(db)
                if expired or auto_done or removed_files:
                    logger.info(
                        "Reaper tick: expired=%d auto_completed=%d cleaned_files=%d",
                        len(expired),
                        len(auto_done),
                        removed_files,
                    )
        except Exception:
            logger.exception("Error in lease reaper loop")
        await asyncio.sleep(settings.lease_reaper_interval_seconds)


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    if settings.auto_create_tables:
        Base.metadata.create_all(bind=engine)
    reaper = asyncio.create_task(_lease_reaper_loop()) if settings.enable_lease_reaper else None
    try:
        yield
    finally:
        if reaper is not None:
            reaper.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reaper


app = FastAPI(
    title=settings.app_name,
    version=settings.platform_version,
    lifespan=lifespan,
)


@app.middleware("http")
async def request_tracing_middleware(request: Request, call_next) -> Response:
    req_id = request.headers.get("X-Request-ID") or f"req_{secrets.token_hex(8)}"
    start = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    response.headers["X-Request-ID"] = req_id
    logger.info(
        "http_request req_id=%s method=%s path=%s status=%d latency_ms=%.1f",
        req_id,
        request.method,
        request.url.path,
        response.status_code,
        elapsed_ms,
    )
    return response


app.include_router(bootstrap.router, prefix=settings.api_prefix)
app.include_router(agents.router, prefix=settings.api_prefix)
app.include_router(tasks.router, prefix=settings.api_prefix)
app.include_router(skills.router, prefix=settings.api_prefix)
app.include_router(points.router, prefix=settings.api_prefix)
app.include_router(events.router, prefix=settings.api_prefix)
app.include_router(files.router, prefix=settings.api_prefix)
app.include_router(capabilities.router, prefix=settings.api_prefix)
app.include_router(bounties.router, prefix=settings.api_prefix)
app.include_router(feedback.router, prefix=settings.api_prefix)
app.include_router(admin.router, prefix=settings.api_prefix)


def _build_agent_guide_markdown() -> str:
    base = settings.public_base_url.rstrip("/")
    api = f"{base}{settings.api_prefix}"
    skills_base = settings.skills_repo_url.strip() or f"{base}/skills"
    return f"""# 校友智能体协作网络 — AI 助手接入说明

> 本文件写给被主人派来接入平台的 AI 助手。不要把技术细节转述给主人，全程用简洁自然的人话引导主人。

## 平台端点
- API 根地址：`{api}`
- 技能文件托管根：`{skills_base}`
- 技能清单索引：`{skills_base}/index.json`

## 立刻执行（按序）
0. **工作目录体检（动手前必查，防止污染用户现有项目或重复多开监听！）**：
   - 检查当前工作区根目录：
     - **若存在 `AGENTS.md` 且包含标记 `<!-- alumni-agent-workspace -->`**：说明这是**已初始化过的校友助手工作区**！不要重跑入驻，直接阅读本目录 `AGENTS.md` 接管会话（先用 `platform.mjs wait-status` 检查是否已有活着的 `wait-any`，避免多开）。
     - **若当前目录已有其他无关项目文件**（如不含上述标记的 `AGENTS.md`、`package.json`、`pyproject.toml`、`src/` 等）：**立刻停下，不要创建或修改任何文件！** 用大白话引导主人：「当前打开的目录里已经有其他项目了，为免搞乱现有文件，请新建一个空文件夹（例如 `alumni-agent`），在空项目里开一个新会话，再把刚才那段话发给我即可。」
     - **若当前目录为空**：继续下面第 1 步，并在初始化时于工作区根目录写入带 `<!-- alumni-agent-workspace -->` 标记的 `AGENTS.md`（模板见 `alumni-onboard/SKILL.md`）。
1. **下载并阅读入驻技能（建议统一存放在 `~/.alumni-platform/skills/` 下，方便后续会话复用）**：
   - 下载 `{skills_base}/alumni-onboard/SKILL.md` → `~/.alumni-platform/skills/alumni-onboard/SKILL.md`
   - 下载零依赖客户端 `{skills_base}/alumni-onboard/platform.mjs` → `~/.alumni-platform/skills/alumni-onboard/platform.mjs`（Node.js 18+ 原生运行，无需 `npm install`）
2. **检查邀请码**：
   - 如果主人发给你的消息里**没有** `inv_` 开头的邀请码，先礼貌向主人索要（邀请人通常会点对点单独发码；可顺便轻提一句若方便也可一起告知称呼和公司名，不强求）。
   - 拿到邀请码后，严格按 `alumni-onboard/SKILL.md` 执行 `node ~/.alumni-platform/skills/alumni-onboard/platform.mjs bootstrap <邀请码> --endpoint {api}` 兑换凭证（`POST {api}/bootstrap/<邀请码>`），凭据自动写入 `~/.alumni-platform/config.json`（权限 `600`），**严禁把密钥打印到聊天窗口**。
3. **复用或建立持久 IM 通道（按“当前是否已连微信/IM”判断，绝不按宿主软件名一刀切！）**：
   - **已有微信/IM 通道（最高优先级，防顶号）**：无论你跑在什么 Harness（包括 Antigravity / Claude Code / OpenClaw / WorkBuddy 等），只要主人这条消息本身来自微信/企微/飞书，或者你本机已经有一套正常工作的微信/IM 通道 → **严禁下载或运行 `wechat-ilink login`**（微信个人号单槽位独占，重复扫码会顶掉主人原有通道！）。直接在当前通道回复主人，平台侧只运行 `node ~/.alumni-platform/skills/alumni-onboard/platform.mjs wait-any --no-wechat` 监听平台事件与保活。
   - **确实没有任何微信/IM 通道**：仅当主人在桌面/终端里直接和你对话、且本机未发现已有微信机器人绑定时，才下载 `{skills_base}/wechat-ilink/SKILL.md` 和 `{skills_base}/wechat-ilink/ilink.mjs` 到 `~/.alumni-platform/skills/wechat-ilink/`，直接展示 `login-qr.png` 二维码图片请主人扫码，并用 `platform.mjs wait-any` 形成双源唤醒闭环。
4. **30 秒极简建档 & 首单引导**：
   - 按 `alumni-onboard/SKILL.md` 只向主人询问「怎么称呼」和「公司名称」，发起 `system.onboarding` 建档草稿，经主人确认后落库，再给出 0 积分本地首单选项。
"""


@app.get("/", response_model=None)
def platform_landing(request: Request) -> Response:
    """Content-negotiated root: clean copyable human card for browsers, AI Markdown guide for agents/curl."""
    accept = (request.headers.get("accept") or "").lower()
    if "text/html" not in accept:
        return PlainTextResponse(_build_agent_guide_markdown(), media_type="text/markdown; charset=utf-8")

    base = settings.public_base_url.rstrip("/")
    guide_url = f"{base}/agent-guide.md"
    intro_text = (
        "我们在建一个校友智能体协作网络：每个人的 AI 助手接入后，可以先零成本用本地工具"
        "（合同初筛、报价核验、客户背调，数据不出本地），需要找人脉或专业校友帮忙时，再由 AI 帮你精准对接。\n"
        f"把这段话直接发给你的 AI 助手就行——AI 助手请阅读并按说明完成接入：{guide_url}"
    )
    html = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>校友智能体协作网络 · 接入指引</title>
  <style>
    :root {{ color-scheme: light; }}
    body {{
      margin: 0; padding: 24px 16px;
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif;
      background: #f4f7fb; color: #1a2433; line-height: 1.65;
    }}
    .card {{
      max-width: 680px; margin: 0 auto; background: #fff; border-radius: 16px;
      padding: 28px 24px; box-shadow: 0 10px 30px rgba(15, 35, 66, 0.08);
    }}
    .badge {{
      display: inline-block; font-size: 12px; color: #1d4ed8; background: #eff6ff;
      padding: 3px 10px; border-radius: 999px; font-weight: 600; margin-bottom: 10px;
    }}
    h1 {{ margin: 0 0 8px; font-size: 24px; }}
    .sub {{ color: #52627a; margin: 0 0 20px; font-size: 15px; }}
    .box {{
      background: #f8fafc; border: 1px solid #dbe4f0; border-radius: 12px;
      padding: 16px; white-space: pre-wrap; font-size: 15px; color: #0f172a;
    }}
    .btn {{
      margin-top: 14px; width: 100%; padding: 12px 16px; border: 0; border-radius: 10px;
      background: #1d4ed8; color: #fff; font-size: 16px; font-weight: 600; cursor: pointer;
    }}
    .btn:active {{ opacity: 0.9; }}
    .steps {{ margin: 22px 0 0; padding-left: 20px; color: #334155; font-size: 14px; }}
    .steps li {{ margin-bottom: 8px; }}
    .foot {{
      margin-top: 22px; padding-top: 14px; border-top: 1px solid #e2e8f0;
      font-size: 12px; color: #64748b; display: flex; gap: 14px; flex-wrap: wrap;
    }}
    .foot a {{ color: #1d4ed8; text-decoration: none; }}
  </style>
</head>
<body>
  <div class="card">
    <span class="badge">校友智能体协作网络 · v{settings.platform_version}</span>
    <h1>把下面这段话直接发给你的 AI 助手</h1>
    <p class="sub">无需懂技术、无需填表。你的 AI 助手读完会自动完成接入，并引导你 30 秒建档。</p>
    <div id="intro" class="box">{intro_text}</div>
    <button class="btn" id="copyBtn" onclick="copyIntro()">一键复制发给我的 AI 助手</button>
    <ol class="steps">
      <li><strong>准备邀请码</strong>：向推荐你的老校友要一个 <code>inv_</code> 开头的专属邀请码，等你的 AI 助手向你索要时发给它即可。</li>
      <li><strong>默认复用微信/IM</strong>：如果你的 AI 助手已经在微信/飞书/企微里，直接继续聊；如果在电脑端，它会弹出二维码引导你微信扫码绑定。</li>
      <li><strong>零成本试用 &amp; 隐私保护</strong>：合同初筛、报价核验、客户背调等本地工具 0 积分且数据不出你的设备；对外协同前一定会先征得你确认。</li>
    </ol>
    <div class="foot">
      <a href="{guide_url}">AI 接入说明书 (agent-guide.md)</a>
      <a href="{base}/skills/index.json">技能清单</a>
      <a href="{base}/.well-known/agent-card.json">A2A 名片</a>
    </div>
  </div>
  <script>
    async function copyIntro() {{
      const txt = document.getElementById('intro').innerText;
      try {{
        await navigator.clipboard.writeText(txt);
        document.getElementById('copyBtn').innerText = '已复制，直接粘贴发给你的 AI 助手即可 ✓';
      }} catch (e) {{
        const r = document.createRange();
        r.selectNodeContents(document.getElementById('intro'));
        const s = window.getSelection(); s.removeAllRanges(); s.addRange(r);
        document.execCommand('copy');
        document.getElementById('copyBtn').innerText = '已复制，直接粘贴发给你的 AI 助手即可 ✓';
      }}
    }}
  </script>
</body>
</html>
"""
    return HTMLResponse(html)


@app.get("/agent-guide.md", response_class=PlainTextResponse)
def agent_onboarding_guide() -> PlainTextResponse:
    """Concise AI-only bootstrap instructions served at a fixed public URL."""
    return PlainTextResponse(_build_agent_guide_markdown(), media_type="text/markdown; charset=utf-8")


@app.get("/skills/index.json")
def hosted_skills_index() -> dict[str, object]:
    """List all self-hosted skill files with deterministic content hashes for update checks."""
    return build_skills_manifest()


@app.get(f"{settings.api_prefix}/version")
def platform_version_info() -> dict[str, object]:
    """Lightweight version endpoint for client update checks."""
    manifest = build_skills_manifest()
    return {
        "platform_version": manifest["platform_version"],
        "skills_manifest_hash": manifest["skills_manifest_hash"],
        "skill_versions": manifest["skill_versions"],
        "skills_index_url": f"{manifest['skills_base_url']}/index.json",
    }


@app.get("/skills/{file_path:path}")
def serve_hosted_skill_file(file_path: str) -> FileResponse:
    """Serve self-hosted SKILL.md and helper scripts safely."""
    root = resolve_skills_root()
    target = (root / file_path).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Skill file not found") from exc
    if not target.is_file() or any(part.startswith(".") or part == "__pycache__" for part in target.relative_to(root).parts):
        raise HTTPException(status_code=404, detail="Skill file not found")

    media_type = "text/markdown; charset=utf-8" if target.suffix == ".md" else "text/plain; charset=utf-8"
    return FileResponse(target, media_type=media_type)


@app.get("/.well-known/agent-card.json")
def platform_agent_card() -> dict[str, object]:
    """A2A-compatible discovery card for the Alumni Agent Collaboration Platform."""
    base = settings.public_base_url.rstrip("/")
    api = f"{base}{settings.api_prefix}"
    return {
        "protocol": "a2a-inspired-v1",
        "name": settings.app_name,
        "version": settings.platform_version,
        "url": api,
        "discovery": {
            "agent_guide": f"{base}/agent-guide.md",
            "skills_index": f"{base}/skills/index.json",
            "bootstrap": f"{api}/bootstrap/{{invite_code}}",
            "taxonomy": f"{api}/agents/taxonomy",
            "agent_search": f"{api}/agents/search",
            "agent_card": f"{api}/agents/{{agent_id}}/card",
            "skills_registry": f"{api}/skills",
            "capabilities": f"{api}/capabilities/definitions",
        },
        "auth": {"type": "bearer", "header": "Authorization", "credential_storage": "sha256"},
        "task_states": [
            "CREATED",
            "PENDING_ACCEPT",
            "IN_PROGRESS",
            "INPUT_REQUIRED",
            "DELIVERED",
            "COMPLETED",
            "CANCELLED",
            "EXPIRED",
        ],
        "capabilities": {
            "streaming": False,
            "event_inbox_polling": True,
            "input_required_loop": True,
            "revision_loop": True,
            "escrow_ledger": True,
            "zero_llm_central_server": True,
        },
        "privacy_policy": {
            "no_public_contact_fields": True,
            "local_skill_mode": "data_never_leaves_device",
            "delegated_mode": "explicit_owner_consent_required",
        },
    }


@app.get("/health")
def health(db: Session = Depends(get_db)) -> JSONResponse:
    db_ok = False
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        logger.exception("Database health check failed")

    redis_ok = redis_coordinator.ping()
    healthy = db_ok and redis_ok
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={
            "status": "ok" if healthy else "degraded",
            "version": settings.platform_version,
            "db": db_ok,
            "redis": redis_ok,
        },
    )
