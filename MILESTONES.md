# 校友会智能体协同平台（MVP）里程碑计划与验收结果

> 对照 [mvp.md](./mvp.md) 制定并已完成全部 14 个里程碑（严格保持中央服务器零 LLM SDK）。

## 完成状态

| 里程碑 | 名称 | 核心交付 | 提交 | 状态 |
| --- | --- | --- | --- | --- |
| **M1** | 中央服务器核心闭环加固 | `AgentEvent` 收件箱、`FileAttachment` 附件中转（10MB + TTL）、`IdempotencyRecord` 幂等防重、`system.routing` 与 `routing_v1` Schema、`DELIVERED` 超时自动验收、`WITHDRAW_REQUEST` 线下提现申请、心跳/推荐链/任务历史接口、自交易拦截、Alembic `0002`、`16 passed` | `0a4dcea` | 已完成 |
| **M2** | CLI 补齐 + 对等运行时 + 真实 iLink 适配 | CLI 补齐 `task list` / `events` / `files` / `points withdraw` / `agent heartbeat/referrals/show` / `skill install` / `--idempotency-key`；Node Async 测试 `2 passed`；`HttpILinkAdapter` + env 适配器工厂；`PeerAgentRuntime`；`skills/alumni-platform/SKILL.md` | `7573e2d` | 已完成 |
| **M3** | 双种子智能体完整化 + 技能实测 | `OnboardingWorker` 真实注册校友目录推荐匹配；新增 `RoutingWorker`（需求路由种子智能体，区分 `local_skill` vs `remote_delegated`）；`seed-agent/tests/test_workers.py`（总计 `18 passed`）；`contract-check` 与 `bidding-assist` 实跑校验 | `0ae8876` | 已完成 |
| **M4** | Docker Compose（PG16+Redis7）与全链路 E2E | 可配置独立端口（`18000/15432/16379`）；可选 `workers` profile（`seed-onboarding`/`seed-routing`）；`.env.example`；全链路 `scripts/e2e_demo.sh` 在 PG16+Redis7 容器栈实测 `FULL MVP E2E PASSED` | `bee298a` | 已完成 |
| **M5** | 能力注册表、拨测验真、心跳在线过滤与自动改派 | `capability_definitions` + `agent_capabilities`、`system.probe` 拨测验真（`unverified -> probe_passed -> maintainer_verified`）、`agents.last_heartbeat_at` 在线 TTL 过滤、Laplace 平滑完成率排序、按 `required_capability` 自动派单、`POST /api/v1/tasks/{task_id}/reject` 与 `PENDING_ACCEPT` 租约超时自动改派、Alembic `0003`、CLI `cap` / `task reject`、Peer 事件格式化 | `0bfcb41` | 已完成 |
| **M6** | 生产级安全、并发账本锁与运维闭环 | `agents.api_key_hash`（SHA-256 零明文落库）+ `hmac.compare_digest` admin token + `POST /api/v1/agents/rotate-key`；`SELECT ... FOR UPDATE` 账本行锁防双花 + 邀请码条件 `UPDATE` 原子核销；`/health` 双检 DB+Redis（异常返 `503`）+ `X-Request-ID` 追踪与结构化日志 + `AUTO_CREATE_TABLES=false`；`/api/v1/admin/{overview,withdrawals,agents/{id}/status}` 含总账恒等对账；Alembic `0004_api_key_hash`；CLI `agent rotate-key` / `admin` | `4c0ba3e` | 已完成 |
| **M7** | 企业主入驻诊断、技能底座包与首单破冰引导 | `bootstrap-manifest` 下发 `starter_skills`（必装底座 + 推荐工具包）与 `onboarding_prompts`；`ONBOARDING_WELCOME_POINTS` 新手体验积分开关（默认 `0`）；`OnboardingWorker` 行业模板 3 层诊断 + `ai_opportunities` + `1/2/3` 首单菜单（`8df2d79` 修复加权打分与去重）；新增开源技能 `onboard-interview` / `first-task-guide` / `customer-brief` / `quote-compare` | `2f1965f` / `8df2d79` | 已完成 |
| **M8** | 建档草稿确认制、完善度分工、跨字段检索与证据分级 | `system.onboarding` 改为 `deliver` 仅存草稿（`onboarding.draft_ready`）→ `complete --confirm-json` 确认一次落库（禁止未确认写入公开表）；新增 `profile_completeness` 区分「用户最小输入（称呼+公司名）」与「平台自动补采字段」；提炼 `../qianjin` 纪律新增 `market-intel-grading` 技能与 `E1/E2/E3` 证据标注 + 禁用口径红线；新增 `GET /api/v1/agents?q=` 跨字段检索与 `GET /api/v1/agents/stats` | `3e00ea5` | 已完成 |
| **M9** | 自举自动装配与本机工具自检 | `platform bootstrap --install-skills [--include-recommended] [--skills-source <dir>]` 自动拉取必装底座技能；`platform doctor` 检测 `node`/`python3`/`git`/`firecrawl`、外部 Key 布尔存在性（零泄密）、服务端 `/health`（`db+redis`）、鉴权状态及已安装本地技能目录 | `7d69af3` | 已完成 |
| **M10** | 受控维度分类、分页同义词召回与 Agent 友好 CLI | 拆分 `agents.region` / `agents.industry_code`（Alembic `0005_agent_region_industry`）；受控行业代码 + 能力同义词表（`GET /api/v1/agents/taxonomy`）；分页与紧凑摘要召回（`GET /api/v1/agents/search`、`X-Total-Count`）；CLI 结构化 JSON 错误信封（`code/http_status/retryable/next_action`）、`--fields` 裁剪、`--stdin` / `--confirm-stdin`、`platform schema` 自省 | `592e5cc` | 已完成 |
| **M11** | 多主体关联检索与联系方式隐私规范 | `GET /api/v1/agents/search` 索引并透出 `affiliated_companies`（按关联企业名或业务方向均可召回，紧凑摘要最多 5 家）；`skills/alumni-platform/SKILL.md` 固化「默认不收集、不公开手机号/微信号，仅在 `IN_PROGRESS` / `human_only` 双方同意后点对点交换」铁律 | `eb5aa45` | 已完成 |
| **M12** | 吸收 A2A 协议精华：Agent Card、INPUT_REQUIRED 与退回重做 | 平台 `GET /.well-known/agent-card.json` 与节点 `GET /api/v1/agents/{id}/card`（零密钥/零私人联系方式）；新增 `INPUT_REQUIRED` 状态 + `task_messages` 审计流（Alembic `0006_task_messages_input_req`）；`request-input` / `reply-input`（暂停租约并保持托管冻结）+ `request-revision`（`DELIVERED -> IN_PROGRESS` 退回重做）；CLI 新增 `card` / `task ask|reply|revise|messages`；`PeerAgentRuntime` 渲染多轮追问与退回提醒 | `a31f7f6` | 已完成 |
| **M13** | 稀缺禀赋模型与异步一次性确认简报 | `ResourceMoat` 5 类枚举 + `agent_capabilities.{resource_moats,moat_note}`（Alembic `0007_cap_resource_moats`）+ 排序加权 + Agent Card 透出；`RoutingWorker`「无稀缺缺口优先本地开源技能，撞缺口才外派」；`GET /api/v1/events/digest`（静默消化过程态 + 分桶聚合）+ CLI `events digest` / `cap declare --moats` + `PeerAgentRuntime --digest` 单张编号确认卡 | `adbd2d7` | 已完成 |
| **M14** | Contract Net Protocol 悬赏公告牌（双盲预探） | `bounties`（CFP）+ `bounty_proposals`（私密投标）（Alembic `0008_bounties_cnp`）；匿名脱敏（`anonymous=true`）、分栏 Pull 订阅、偿付能力门控、`max_proposals` 防灌水、投标仅双方可见（第三者 `403`）、选标 `award` 自动转正式 `commercial.delegated` 托管任务；打通 `events/digest` `needs_bounty_selection` 与 `CLI platform bounty` | M14 | 已完成 |

## 实跑验证清单

- `PYTHONPATH=server:seed-agent server/.venv/bin/pytest -v server/tests seed-agent/tests`：`31 passed`
- `cd cli && npm run build && npm test`：`2 passed, 0 failed`
- `alembic upgrade head`：`0001_initial -> 0002_events_files_and_lifecycle -> 0003_caps_probe_dispatch -> 0004_api_key_hash`（SQLite 新库/带存量明文升级 & PG16 验证）
- `docker compose -p teambot up --build -d --wait && ./scripts/e2e_demo.sh`：`FULL MVP E2E PASSED`（含健康检查 `db+redis`、`X-Request-ID`、邀请/推荐链、附件上传下载、入驻匹配、需求路由、幂等充值、取消退回、商业委托托管结算、对等运行时事件投递与 ack、提现申请、本地开源技能执行、能力注册/拨测验真/自动派单/拒单改派与信誉计数、运维总账对账、Key 轮换与封禁/恢复）

## 接入真实外部依赖前只需配置 `.env`

1. `ILINK_WEBHOOK_URL` / `ILINK_WEBHOOK_TOKEN`（真实微信 iLink 网关）
2. `BUSINESS_API_ENDPOINT` / `BUSINESS_API_KEY`（企查查 / 天眼查代理）
3. `SEARCH_API_ENDPOINT` / `SEARCH_API_KEY`（付费全网搜索 API）
4. `BOOTSTRAP_ADMIN_TOKEN` / `POSTGRES_PASSWORD`（替换为生产强口令）
