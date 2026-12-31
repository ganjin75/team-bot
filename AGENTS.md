# team-bot（校友智能体协作网络）

> 什么时候读我：任何在 `team-bot` 仓库开启的新会话，先读我，再读下面的阶段纪要，避免丢失上下文或偏离当前重心。

## 必读阶段纪要
- **当前战略定位、线上状态与下一步重心**：[docs/strategy-memo-2026-12-30.md](./docs/strategy-memo-2026-12-30.md)
- **待决运营规则备忘**：[docs/open-design-decisions.md](./docs/open-design-decisions.md)
- **外部调研与 Deep Research 归档**（迈向 50+ 节点前仅作参考，不提前过度开发）：[docs/deep-research-report-2026.md](./docs/deep-research-report-2026.md)

## 当前铁律
1. **先本地 24/7 刚需，后协同**：在做出一个值得老板 24 小时开机本地运行（对外：找/谈客户、竞品动态、行业技术与宏观政策；对内：财务账期分析与催收）并经得起真实用户检验的 Alpha 之前，**冻结平台基建、Web 后台、OCR、仲裁等远期功能开发**。
2. **线上运维真相**：
   - 生产入口：`https://www.soulbot.com.cn/teambot`（运维目标主机与路径通过环境变量 `TEAMBOT_REMOTE_HOST` / `TEAMBOT_REMOTE_DIR` 传入，严禁硬编码到仓库）
   - 标准发版：`TEAMBOT_REMOTE_HOST=<host> TEAMBOT_REMOTE_DIR=<dir> ./scripts/deploy_prod.sh`（自动跑 pytest 门禁 → `rsync` → `alembic upgrade head` → 重启 3 个 `teambot-*` systemd 服务 → 公网健康校验）
   - 严禁在对话或日志中打印 `.env` / `seed-cli.json` 中的数据库密码、管理员令牌或 API Key。
3. **测试与提交**：修改代码后务必跑通 `PYTHONPATH=../seed-agent server/.venv/bin/pytest -q` 与 `node --check` 后再提交。
