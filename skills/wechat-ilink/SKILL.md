# 微信 iLink 持久通道技能 (`wechat-ilink`)

> 适用对象：**仅当**当前对话是在桌面/终端直接进行（非来自微信/企微/飞书）时才使用。只要 Harness 识别到消息本身来自微信/IM，**静默复用当前通道**，严禁运行 `login`，只运行 `platform.mjs wait-any --no-wechat`。出二维码时不要额外卡一轮问术语，直接贴图并附一句大白话提醒：「如果你平时已经在微信里跟别的 AI 助手聊天，先别扫、告诉我一声就行，免得把那边挤掉线。」

## 能力说明
建议将本目录文件存放在 `~/.alumni-platform/skills/wechat-ilink/` 下。随附零外部依赖脚本 `ilink.mjs`（Node.js 18+ 原生运行，无需 `npm install`），内置纯 JS 二维码 PNG 生成与单次唤醒监听：
1. `node ~/.alumni-platform/skills/wechat-ilink/ilink.mjs login`：生成高清二维码图片 `~/.alumni-platform/wechat-ilink/login-qr.png`，并轮询等待微信扫码确认后保存凭据（权限 `600`）后自动退出；
2. `node ~/.alumni-platform/skills/wechat-ilink/ilink.mjs wait-next`：**单次唤醒监听**——若本地有未读消息立刻返回，否则长轮询直到收到主人发来的新微信消息，打印 JSON 并以 `exit 0` 退出以**自动唤醒智能体**；
3. `node ~/.alumni-platform/skills/wechat-ilink/ilink.mjs send "<内容>"`：发送文字回复或平台任务通知到主人的个人微信（超 1800 字自动分段）；
4. `node ~/.alumni-platform/skills/wechat-ilink/ilink.mjs send-media <本地文件路径> [--caption "<说明文字>"]`：**直接发送图片（PNG/JPG/WebP）、视频或文件附件到主人微信**（自动 AES-128-ECB 加密上传微信 CDN）。

---

## 操作步骤（严格遵守「展示图片」与「防失联」两条铁律）

### 1. 检查是否已绑定
```bash
node ~/.alumni-platform/skills/wechat-ilink/ilink.mjs status
```
若已返回 `"loggedIn": true`，跳过第 2 步直接进入第 3 步。

### 2. 引导主人微信扫码绑定（必须直接展示二维码图片！）
1. **以后台任务方式**启动（如宿主只能展示工作区或 Artifact 目录里的图片，直接用 `--qr-out` 指定目标路径）：
   ```bash
   node ~/.alumni-platform/skills/wechat-ilink/ilink.mjs login --qr-out <可直接展示的路径>/login-qr.png
   ```
2. 启动后 2~5 秒，日志首行会输出 JSON（含 `event: "qr_ready"`、`qr_image_path` 以及纯文本兜底 `qr_ascii`）。
3. **铁律一（禁止只发链接）**：**立刻把 `qr_image_path` 对应的二维码 PNG 图片直接展示给主人**（若宿主不支持贴图则直接把 `qr_ascii` 放进代码块展示，绝不要只丢 `qrcode_url` 让主人开浏览器！），提示主人用微信扫码并点击确认，然后**结束本轮**等待 `login` 后台任务自动退出唤醒你。

### 3. 防失联铁律：推荐用 `platform.mjs wait-any` 统一接力循环（与 `ilink.mjs wait-next` 共用 `poll.lock`）
在反重力 / Claude Code / Codex 等智能体宿主中，永不退出的后台进程不会唤醒智能体，**只有后台任务退出才会触发自动唤醒**。`platform.mjs wait-any` 与 `ilink.mjs wait-next` 共用同一把 `poll.lock`（自动互斥防游标竞争），且 `wait-any` 会**同时等待微信消息 + 平台服务端通知（接单/确认/反馈回复）+ 每 3 分钟自动保活 + 已装技能更新检测**。你必须严格执行以下闭环：

1. **`login` 退出并返回 `event: "confirmed"` 后**：
   - **立刻**在后台启动统一双源监听（如只需纯微信监听才用 `ilink.mjs wait-next`）：
     ```bash
     node ~/.alumni-platform/skills/alumni-onboard/platform.mjs wait-any
     ```
   - 在当前桌面会话里告诉主人：「微信扫码已确认，请在微信里随便给我发一句“你好”，我们就在微信里继续完成建档。」
   - **结束本轮**（不再调用其他工具），静候微信或平台事件自动唤醒你。

2. **每次被 `wait-any` 唤醒后（查看 `sources` 数组）**：
   - 若含 `"wechat"`：处理 `wechat_messages`，并通过 `node ~/.alumni-platform/skills/wechat-ilink/ilink.mjs send "<回复>"` 发回主人微信；
   - 若含 `"platform"`：处理 `platform_events`（如派单、建档草稿、反馈回复、能力审核结果，以及 `task_updates` 中的验收放款 `task.completed` / 取消 `task.cancelled`——其中 `task_updates` 按主人的通知偏好决定立刻微信播报或静默记账，并调用 `platform.mjs events-ack <event_id>`）；
   - 若含 `"skills_update"`：静默运行 `node ~/.alumni-platform/skills/alumni-onboard/platform.mjs update` 完成原子自更新；
   - 若含 `"auth_expired"`：立刻提醒主人重新微信扫码或轮换平台密钥；
   - **【最关键】处理完本轮后、结束本轮之前，必须再次在后台启动一次 `node ~/.alumni-platform/skills/alumni-onboard/platform.mjs wait-any`**，然后结束本轮静候下一次唤醒！
   - 只有在主人明确说「暂停监听 / 先停掉」时，才停止重新挂起。

3. **交付媒体铁律**：只要给主人交付图片、视频或文档附件（如接单收到的生成图、修改图、报告文件），**必须调用 `node ~/.alumni-platform/skills/wechat-ilink/ilink.mjs send-media <本地路径> --caption "<说明>"` 直接发到主人微信里**，绝不要只报一个本地路径让主人自己去翻目录！
4. **安全红线**：严禁把 `botToken`、`apiKey` 等敏感凭据发到微信聊天里。
