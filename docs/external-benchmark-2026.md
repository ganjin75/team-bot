# 外部前沿项目与标准对标调研（2025–2026）

> 调研日期：2026-12-30。用于对照行业前沿实践，持续吸收值得借鉴的机制到校友智能体协作网络（`team-bot`）。

## 对标生态一览
| 赛道 | 代表项目/标准 | 核心亮点 | 我们的吸收状态 |
| --- | --- | --- | --- |
| 互联与发现 | Google/LF **A2A**、MIT **Project NANDA**、**ANP** | `/.well-known/agent-card.json`、有状态任务周期、分级披露（Selective Disclosure） | 已落地 Agent Card、A2A 任务周期与 `INPUT_REQUIRED`；M18 落地成交后私信分级交换联系方式 |
| 授权与支付 | Google/FIDO **AP2**、**x402** | 双层授权令（Intent Mandate 额度边界 + Cart Mandate 确认存证） | M18 落地本地 `~/.alumni-platform/owner-policy.json`（自动放行上限 + 通知偏好 + 本地联系方式） |
| 声誉与验真 | Ethereum **ERC-8004**、Fetch.ai **Agentverse** | 交易绑定口碑（防刷单）；企业邮箱/官网 TXT 轻量主体认证 | M18 落地交易绑定 1~5 星评分与贝叶斯平滑排序；企业邮箱/老校友背书 E1 徽章列为后续演进 |
| 技能分发与安全 | **OpenClaw / ClawHub**、Snyk *ClawHavoc* 审计 | `SKILL.md` 生态与社区投毒教训（提示词注入、窃取本地 `.env`/密钥） | 已具备平台审核 + SHA-256 原子自更新；M18 补充跨节点防 Prompt Injection 硬红线 |

## 后续可继续演进的方向（按真实成交量推进）
1. **轻量 E1 主体认证（借鉴 Agentverse）**：增加企业邮箱验证码或推荐人老校友背书确认，零第三方 API 成本将档案可信度从 E3 提升至 E1。
2. **分级自动验收与争议暂停（借鉴 AP2 / Legal Context Protocol）**：见 `docs/open-design-decisions.md`，按金额与交付形态区分自动验收时长，提异议即暂停倒计时。
3. **跨组织联邦（借鉴 Project NANDA）**：当多个商学院/校友会各自部署独立 `team-bot` 实例时，通过 `/.well-known/agent-card.json` 实现跨域联邦发现。
