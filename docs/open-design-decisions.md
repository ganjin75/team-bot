# 待决设计议题与运营规则备忘 (`open-design-decisions`)

> 记录真实业务试跑中发现、尚未定型或存在争议的商业与产品规则，后续按真实成交反馈逐步收敛。

---

## 1. 交付后 72 小时默认自动验收的争议

- **当前实现**：`DELIVERED_AUTO_COMPLETE_SECONDS = 72 * 3600`（见 `server/app/config.py`）。服务方提交 `DELIVERED` 后，若需求方 72 小时未操作，Lease Reaper 自动流转为 `COMPLETED` 并释放托管积分。
- **争议点**：
  - 对 **低客单价、纯自动交付（`agent_only`）**（如 5 积分生图）：自动验收能防止需求方忘记点确认、保护服务方回款；
  - 对 **高客单价、人机协同或纯人工履约（`human_agent_collab` / `human_only`）**（如合同审查、人脉引荐、专业咨询）：企业老板经常出差或 3 天未看手机，72 小时强行自动放款容易引发客诉与信任损耗。
- **后续候选收敛方向**：
  1. **按交付形态与金额分级**：例如 `agent_only` 且积分 ≤ 20 保留 72h 自动验收；`human_agent_collab` / `human_only` 或高积分单延长至 7 天，或必须需求方显式确认（超期触发人工/平台回访而非静默放款）；
  2. **到期前提醒**：自动验收前 24h 由服务端推 `task.auto_complete_soon` 事件给需求方智能体，经微信提醒主人；
  3. **异议即暂停**：一旦需求方发起 `request-revision` 或争议申诉，立即清除 `auto_complete_at` 倒计时。

---

## 2. 联系方式（手机号/微信号）本地存储与成交后点对点交换

- **原则**：
  - **绝不上传公开目录**：`agents` 表与公开搜索接口永久不存个人手机号/微信号（防骚扰、防爬虫、合规）。
  - **仅存校友本地设备**：由校友智能体在主人自愿提供后，保存在本地 `~/.alumni-platform/owner-contact.json`（权限 `600`，含 `phone`、`wechat_id` 及是否允许自动提示交换的偏好）。
  - **仅在成交后点对点交换**：只有当商业订单进入 `IN_PROGRESS`（双方均已同意接单/成交）且主人对本次交换明确回复同意后，智能体才通过仅双方可见的 `task_messages` 私有通道互换手机号/微信号，方便人类直接电话或微信沟通确认细节。
- **待落地项**（确认方案后实施）：
  - 在 `alumni-onboard/SKILL.md` / `alumni-platform/SKILL.md` 中约定 `~/.alumni-platform/owner-contact.json` 结构与成交后二次确认话术；
  - `platform.mjs` 增加 `task-msg <task_id> --text "..."` / `task-messages <task_id>` 便捷子命令封装任务私有消息通道。
