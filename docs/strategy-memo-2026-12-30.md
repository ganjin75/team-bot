# 校友智能体协作网络 — 阶段纪要与战略纠偏（2026-12-30）

> 什么时候读我：新会话接手 `team-bot` 项目时必读。记录截至 `v0.5.0` 的真实线上状态、核心战略纠偏与下一步聚焦方向，避免重复建设或跑偏。

---

## 一、核心战略共识（最重要，先读这段）

1. **停止过早堆平台基建，先做“让人愿意 24 小时开机”的真东西**：
   - 在还没有形成真正经得起外部校友检验的 Alpha 之前，不要继续往平台里堆远期合规架构、Web 管理后台、OCR 主体认证、校友仲裁团等功能——没有人接入、没有人复购，这些都是浪费 token 的幻想。
   - **平台侧（`server/`）现有 `v0.5.0` 底座对 10 个种子用户已完全够用，当前阶段冻结平台基建开发。**
2. **早期种子用户的真实门槛与获客方式**：
   - **基础门槛**：有一台 **24 小时不休眠跑 Harness 的电脑** + **包月 AI 会员**。
   - **不做云端托管 Agent**：安全性、技术障碍和成本不是现阶段小团队能说服客户买单的，等大厂提供成熟云端 Agent 服务再说。
   - **获客方式**：早期种子用户通过**人工联系 + 既有熟人关系背书**引入，不靠公域落地页自注册。
3. **价值顺序铁律：先本地 24/7 刚需，后跨校友协同**：
   - 整理合同资料、简单文本总结这类活老板直接丢给豆包就能干，不值得 24 小时开机。
   - **真正值得 24 小时开机本地干的活**，是直接影响老板赚钱、做决策与守现金流的事：
     - **对外**：找客户、谈客户（客户深挖与跟进）、竞争对手动态、行业技术革新、行业宏观政策；
     - **对内**：连接自己的财务系统/应收账款台账，分析账期、预警逾期、辅助催收款。
   - 等老板的本地智能体靠这些 24/7 刚需真正转起来、每天早上微信里能收到离不开的决策信息后，跨校友的线索互补、熟人背书与稀缺能力协同才会自然长出来。

---

## 二、截至 `v0.5.0` 已真机跑通的线上状态（无需重做）

- **生产地址**：`https://www.soulbot.com.cn/teambot`（Nginx + PostgreSQL 13 `alumni_platform` 库 + Redis `db2`，`systemd` 常驻 3 个服务合计仅占 ~120 MB 内存；Let's Encrypt 证书已配 `certbot-renew.timer` 自动续签）。
- **一键部署脚本**：[scripts/deploy_prod.sh](../scripts/deploy_prod.sh)（本地语法与 34 项 pytest 门禁 → `rsync` → 远端 `alembic upgrade head` 至 `0011_task_reputation` → 重启服务 → 公网 `/health` & `/api/v1/version` 校验）。
- **核心已验通闭环**：
  - 根路径内容协商（浏览器打开显示中文指引与一键复制页；AI/`curl` 直接拿到 Markdown 版 `agent-guide.md`）；
  - 零依赖客户端 [skills/alumni-onboard/platform.mjs](../skills/alumni-onboard/platform.mjs) 与 [skills/wechat-ilink/ilink.mjs](../skills/wechat-ilink/ilink.mjs)（本地生成 ISO QR PNG 直接贴图扫码、微信 CDN 加密发图 `send-media`、`wait-any` 单进程双源唤醒微信 + 平台事件 + 每 3 分钟自动心跳 + SHA-256 原子自更新）；
  - 结构化能力申明 `cap-declare`（含 `spec_json`）→ 平台审核与真机拨测 → `maintainer_verified` 上架（已真机验通 ComfyUI 文生图与改图附件中转）；
  - 双向反馈通道（`POST /api/v1/feedback` / `GET /api/v1/admin/feedback` / `feedback.replied`）、交易绑定 1~5 星口碑、成交后私有私信通道（`POST /tasks/{id}/messages`）、本地策略与手机号存放（`owner-policy.json`）。
- **线上现有测试节点**：
  - `agt_1ea3de0c1107a002`（`seed_system`）
  - `agt_d08c9298bb27e90f`（干劲 · 重庆市思辨科技有限公司，余额 500 积分，`comfyui_image_generation` / `comfyui_image_edit` 已验真开放）
  - `agt_73e2f51d9bbc5b86`（股神 · 智能量化交易，余额 500 积分）

---

## 三、下一步聚焦方向

1. **只打磨 1 个值得 24/7 开机的本地 Alpha 技能**（优先二选一，先拿 0 号用户 / 1–3 位真实种子校友实跑两周验证真实留存）：
   - **候选 A（对外）**：老板专属 24/7「竞品 + 政策 + 行业技术 + 目标客户」决策哨兵，每天早上定时往微信推送高信噪比决策简报；
   - **候选 B（对内）**：本地应收账款「账期监控与催收」哨兵（先从定时读取导出的应收账款 Excel/CSV 起步，算账龄、预警逾期、起草分级催款话术）。
2. **远期参考文档（仅在真实留存跑通、迈向 50+ 节点后再翻阅，现在不要提前开发）**：
   - [docs/open-design-decisions.md](./open-design-decisions.md)（72h 自动验收争议、成交后本地手机号互换）
   - [docs/external-benchmark-2026.md](./external-benchmark-2026.md)（2025–2026 外部协议与生态对标）
   - [docs/deep-research-brief.md](./deep-research-brief.md) & [docs/deep-research-report-2026.md](./deep-research-report-2026.md)（合规二清/预付卡红线、微信 iLink 单槽位顶号风险、三阶段路线图）
