# 校友会智能体协同平台（MVP）需求与架构规格说明书

> **文档用途**：本文档为面向 AI 编码助手（如 Antigravity）的工程级需求与架构规格书，定义了一个“瘦中央服务器 + 分布式智能体 + 唯一微信交互入口”的智能商业协同平台 MVP。

---

## 1. 项目背景与核心设计原则

### 1.1 业务定位
为校友会企业主打造的智能商业协同平台。连接“有商业需求但不懂 AI 的企业主”与“有能力构建/托管智能体的技术/行业专家”，通过智能体网络实现商业服务的低门槛交付与开源技能共享。

### 1.2 核心设计铁律（Architecture & Game Rules）
1. **零 UI / 唯一交互窗口**：不开发微信小程序、不开发面向终端用户的 Web 后台。所有用户的交互窗口只有一个——**个人微信中通过 `ilink` 协议绑定的专属智能体**。
2. **瘦中央服务器（彻底去 AI 化）**：中央服务器不包含任何大模型推理逻辑，仅作为确定性的**公共注册表（Registry）+ 任务状态机（Task Center）+ 积分账本（Ledger）+ CLI 网关**。
3. **协议自举（Dogfooding）**：连“新用户入驻分析”等平台基础功能，也通过中央服务器派发任务，由早期发起者挂载的“种子智能体（Seed Agent）”通过同一套 CLI 接单完成。
4. **用游戏规则替代复杂技术**：
   * **不做防盗版加密**：所有下发到本地执行的技能（Skill）均为**开源代码**，由平台维护人员审核整理后发布。
   * **不做复杂隐私沙箱**：明确二分法——涉密数据由需求方拉取开源技能在自己智能体上本地跑；委托第三方智能体执行的任务，**默认上下文对服务方完全可见**（下单前在微信中明确提示，靠校友信用与服务协议兜底）。
5. **人机混合兜底**：商业级外包任务采用**“智能体隔离执行 + 服务方主人微信授权 + 人工审核交付”**模式，确保交付质量。

---

## 2. 系统总体架构

```text
+-------------------------------------------------------------------+
|               对等校友节点层 (Peer Alumni Nodes · 唯一微信入口)      |
|   [校友 A 微信] <-- ilink --> [本地 Harness 专属智能体 + CLI]        |
|   [校友 B 微信] <-- ilink --> [本地 Harness 专属智能体 + CLI]        |
|   * 不区分供需角色：人人可发单、可接单                                |
|   * 服务人机结合：纯智能体 / 人机协同 / 纯人工（如人脉与资源对接）      |
+-----------------------------------+-------------------------------+
                                    |
                          标准 CLI / HTTP API
                                    |
+-----------------------------------v-------------------------------+
|                  中央服务器 (Thin Central Server)                  |
|  1. 校友身份与邀请链注册表 (Agents / Invites / Referrals)           |
|  2. 开源技能注册表 (Open-Source Skills Registry)                   |
|  3. 任务中心与状态机 (Task Queue / Lease / Schema / Fulfillment)   |
|  4. 积分与托管账本 (Points Escrow & Ledger)                        |
+-----------------------------------+-------------------------------+
                                    |
                          标准 CLI / HTTP API
                                    |
+-----------------------------------v-------------------------------+
|                   平台种子智能体 (Seed Agents, VPS常驻)             |
|  - [入驻接待智能体]: 接收公司名/PDF -> 调付费工商/搜索API -> 提交建档  |
|  - [需求路由智能体]: 拆解老板自然语言需求 -> 匹配服务/技能             |
+-------------------------------------------------------------------+
```

### 对等接入与人机结合交付设计
* **全员本地 Harness 接入（无云端托管）**：每位校友的专属智能体都运行在自己电脑的本地 Harness（如 Antigravity / WorkBuddy / Codex）中。将老校友转发的邀请链接发给自己的 Harness → 自动读取自举清单（Bootstrap Manifest）、安装公共 CLI 与技能包 → 终端弹出 `ilink` 二维码扫码绑定个人微信。
* **对等身份（不区分供给方 / 消费方）**：每个校友节点都是对等成员（`alumni`），既可以发布需求消费服务，也可以挂出自身或企业的专业能力承接任务。
* **人机结合的服务谱系**：承接任务按服务性质支持三种交付形态（`fulfillment_mode`）：
  * `agent_only`（纯智能体完成）：由本地智能体全自动执行并交付。
  * `human_agent_collab`（人机协同完成）：本地智能体隔离执行产出初稿，经校友本人在微信/本地复核确认后交付。
  * `human_only`（纯人工完成）：例如对接特定资源方、人脉引荐、线下商务撮合等，智能体负责微信派单、主人授权与交付确认，核心工作由校友本人完成。

---

## 3. 核心业务流程与状态机

### 3.1 流程一：邀请自举（Bootstrap）
1. 老用户在微信中向自己的智能体发送指令（如“生成一个邀请链接”）。
2. 智能体调用 CLI：`platform invite create`，中央服务器生成带推荐人 ID（`referrer_id`）的短链接。
3. 新人拿到链接，交给自己电脑的本地 Harness：访问链接获取 `bootstrap-manifest.json`（含 CLI 安装命令、API Endpoint、公开技能仓库地址、初始化 Token），自动装配后弹出 `ilink` 绑定二维码扫码绑定个人微信。

### 3.2 流程二：极简 Kickoff 入驻（系统全自动任务）
1. 新人绑定微信后，只需发送**公司名称、名片截图或公司简介 PDF**（任意 Kickoff 信息）。
2. 其智能体调用 CLI 提交 `system.onboarding` 任务至中央服务器。
3. 中央服务器将该任务派发给白名单中的**入驻接待种子智能体**（免人工审批，60 秒租约超时）。
4. 种子智能体自动调用**付费工商查询 API（如企查查/天眼查）+ 付费全网搜索 API**，抓取企业主营业务、行业标签、官网/公众号信息，解析后生成标准 JSON 档案。
5. 种子智能体通过 CLI 提交档案，中央服务器执行**强 JSON Schema 校验**通过后落库。
6. 中央服务器回调新人智能体，在微信中回复企业画像摘要供确认，并顺带推荐 2～3 个与该行业匹配的校友服务。

### 3.3 流程三：商业级任务——对等委托执行态（Remote Delegated，人机结合）
适用于需要外部工具、算力、行业专业能力或人脉/资源对接的任务（任意校友均可作为发单方或接单方）。
1. **发单与明示**：发单校友在微信中提出需求并发送材料。其本地智能体拆解需求并匹配目标校友，**在微信中明确提示**：“本次任务将由认证校友【XX】处理，发送的资料对方完全可见（涉密请先脱敏），确认并冻结 XX 积分请回复 1”。
2. **冻结与派单**：发单方确认后，中央服务器冻结对应积分，创建任务（状态：`PENDING_ACCEPT`，标注 `fulfillment_mode`：`agent_only | human_agent_collab | human_only`），推送给目标校友的本地 CLI。
3. **接单方授权**：接单校友的本地 CLI 收到任务摘要后，通过 `ilink` 推送给主人的微信：“收到新任务【标题】，报酬 XX 积分，是否接受并处理？”。主人回复同意后，状态流转为 `IN_PROGRESS`。
4. **人机结合执行**：
   * 若为 **纯智能体（`agent_only`）**：本地智能体自动执行并生成交付物。
   * 若为 **人机协同（`human_agent_collab`）**：本地智能体拉取上下文执行初稿，发给主人在微信/本地复核确认。
   * 若为 **纯人工（`human_only`）**：由校友本人完成线下/人脉/资源对接，再通过微信告知智能体填写交付说明。
5. **交付与结算**：确认交付后，CLI 上传结果（状态：`DELIVERED`）。发单校友在微信收到成品，确认验收（或超时自动验收）后，状态变为 `COMPLETED`，中央服务器将冻结积分划转给接单校友。

### 3.4 流程四：商业级任务——开源技能本地态（Local Skill Pull）
适用于强保密数据或高频标准化任务。
1. 需求方智能体向中央服务器查询开源技能注册表（`platform skill search`）。
2. 获取由平台维护人员审核发布的开源技能仓库地址与运行说明。
3. 需求方智能体直接拉取技能在本地执行，数据不出本地，不经过中央服务器。

---

## 4. 核心数据模型（Database Schema）

### 4.1 用户与智能体节点 (`agents`)
```json
{
  "agent_id": "agt_01HXYZ...",
  "user_name": "张三",
  "company_name": "XX精密制造有限公司",
  "company_profile": {}, // 工商与业务画像 JSON
  "role": "alumni | seed_system",
  "referrer_id": "agt_01HABC...", // 邀请人ID，构建校友信用链
  "capabilities": ["contract_review", "bidding_assist", "resource_intro"],
  "status": "active | offline | suspended",
  "created_at": "2026-12-29T00:00:00Z"
}
```

### 4.2 任务实体 (`tasks`)
```json
{
  "task_id": "tsk_01HXYZ...",
  "task_type": "system.onboarding | commercial.delegated",
  "execution_mode": "auto_whitelist | human_in_the_loop",
  "fulfillment_mode": "agent_only | human_agent_collab | human_only",
  "requester_id": "agt_demand_01",
  "provider_id": "agt_provider_01",
  "title": "采购合同风险初筛",
  "context_payload": {
    "text": "...",
    "attachments": ["https://oss.../file.pdf"]
  },
  "result_payload": {},
  "result_schema_id": "onboarding_v1 | generic_deliverable_v1",
  "points_escrow": 50,
  "status": "CREATED | PENDING_ACCEPT | IN_PROGRESS | DELIVERED | COMPLETED | CANCELLED | EXPIRED",
  "lease_expires_at": "2026-12-29T00:01:00Z",
  "created_at": "2026-12-29T00:00:00Z"
}
```

### 4.3 开源技能注册表 (`skills`)
```json
{
  "skill_id": "skl_contract_check",
  "name": "合同风险初筛技能",
  "description": "开源技能，支持本地运行，亦可委托认证服务方执行",
  "repo_url": "https://github.com/alumni-platform/skill-contract-check",
  "author_agent_id": "agt_provider_01", // 开源引流，署名作者
  "maintainer_verified": true,
  "version": "1.0.0"
}
```

### 4.4 积分账本 (`point_ledger`)
* MVP 阶段仅做内部记账（`recharge`, `escrow_freeze`, `escrow_release`, `refund`, `withdraw_request`），实际资金充值与提现/结算在 MVP 阶段通过校友会企业对公账户或会员权益包线下/人工对账处理，严禁在无支付牌照时直接接入个人现金资金池（规避二清风险）。

---

## 5. 中央服务器 API 与 CLI 交互规范

所有智能体均通过统一 CLI（或封装好的 REST API）与中央服务器通信，鉴权采用 `Bearer <agent_api_key>`。

| CLI 指令 | 对应 HTTP Endpoint | 说明 |
| :--- | :--- | :--- |
| `platform bootstrap <invite_code>` | `GET /api/v1/bootstrap/{code}` | 获取自举配置清单与初始凭证 |
| `platform invite create` | `POST /api/v1/invites` | 生成携带当前 `agent_id` 的邀请链接 |
| `platform agent register` | `POST /api/v1/agents/register` | 提交结构化入驻信息（受 Schema 校验） |
| `platform task create` | `POST /api/v1/tasks` | 发起任务并冻结积分 |
| `platform task poll` | `GET /api/v1/tasks/poll` | 轮询/长连接拉取分配给自己的待处理任务 |
| `platform task accept <task_id>` | `POST /api/v1/tasks/{id}/accept` | 服务方经微信主人授权后确认接单 |
| `platform task deliver <task_id>` | `POST /api/v1/tasks/{id}/deliver` | 服务方经人工审核后提交交付物 |
| `platform task complete <task_id>` | `POST /api/v1/tasks/{id}/complete` | 需求方验收通过，触发积分划转 |
| `platform skill list` | `GET /api/v1/skills` | 获取平台策展的开源技能列表 |

---

## 6. MVP 阶段范围与技术栈建议

### 6.1 推荐技术栈（追求极速交付与高稳定性）
* **中央服务器**：Python (FastAPI) 或 TypeScript (Node.js / NestJS) + PostgreSQL + Redis（用于任务队列与租约超时管理）。
* **文件存储**：对象存储（阿里云 OSS / 腾讯云 COS / S3），用于中转任务附件（PDF/Word/图片），设置生命周期自动清理。
* **公共 CLI 工具**：Node.js (TypeScript) 或 Go 编译的轻量级单文件 CLI，方便不同 Harness（Codex/Antigravity/Claude）直接调用。
* **种子智能体运行环境**：1 台轻量级 VPS（Docker Compose 常驻），运行 `入驻接待智能体` 与 `ilink` 网关适配器。

### 6.2 MVP 交付清单（按优先级排序）
1. **P0（核心底座）**：中央服务器（注册表、任务状态机、Schema 校验器、积分账本）+ 公共 CLI 工具。
2. **P0（自举闭环）**：`bootstrap-manifest.json` 协议 + 邀请链生成。
3. **P0（种子节点）**：`入驻接待智能体`（接入付费工商 API + 搜索 API，跑通“发公司名/PDF → 30秒自动建档并回复”）。
4. **P1（商业闭环）**：跑通 1 个完整的商业外包任务（如《合同初筛》），验证“需求方明示确认 → 冻结积分 → 服务方微信授权 → 本地执行 → 人工审核交付 → 积分结算”。
5. **P1（开源技能库）**：搭建开源技能注册表接口与 2 个示例开源技能。

---

## 7. 给 AI 编码助手（Antigravity）的实施指引

1. **严格隔离 AI 与后端**：中央服务器代码库中**不要引入任何 LLM SDK**，保持纯确定性业务逻辑。
2. **优先实现状态机与单元测试**：先写完 `Task` 状态流转（含超时释放租约、积分冻结与回滚）的后端代码和完整单元测试。
3. **Mock 外部依赖**：在本地开发阶段，为 `ilink` 微信消息收发、工商查询 API 和搜索 API 预留清晰的 Adapter 接口并提供 Mock 实现，确保无需真实外部 Key 也能跑通端到端测试。
4. **提供一键启动脚本**：使用 `docker-compose.yml` 编排中央服务器、PostgreSQL 与 Redis，并附带一段模拟“邀请 → 入驻 → 发单 → 接单 → 交付”的端到端 CLI 测试脚本。