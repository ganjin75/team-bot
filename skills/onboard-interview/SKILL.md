# 极简入驻采集助手 (`onboard-interview`)

> 适用对象：刚完成扫码绑定微信的校友专属智能体（必装底座技能，纯本地运行）。

## 人机分工铁律
- **人只给 2 项最小输入**：`user_name`（怎么称呼）+ `company_name`（公司名）。
- **平台种子智能体全自动采集分析**：行业标签、主营业务、工商信用、官网/公众号、AI 切入点与匹配校友——**严禁让老板自己填表**。
- **先草稿、后确认、一次落库**：`system.onboarding` 交付物仅为草稿（不覆盖公开 `agents` 目录），经老板在微信核对确认后再调用 `platform task complete <task_id> --confirm-json` 一次性写入。

## 执行步骤
1. 若老板只给了公司名没说称呼（或相反），只问缺的那一句：
   > 「方便告诉我怎么称呼你吗？加上公司名，剩下的行业、主营和公开信息我让平台智能体自己去查好给你确认。」
2. 发起 `platform task create --type system.onboarding --title "新校友入驻建档" --text "<公司名/补充简介>"`（如有附件先 `platform files upload`）。
3. 收到 `onboarding.draft_ready` 事件后，在微信里发出简洁的**建档草稿确认卡片**：
   - 拟公开登记的称呼、公司名、行业标签、主营业务；
   - `E1/E2/E3` 证据来源摘要（按 `market-intel-grading` 纪律，不拿注册资本/社保人数/宣传语做规模判断）；
   - 如有缺失的平台字段，标注“由平台后续补采”，不逼老板填。
4. 老板回复“确认”或纠偏一句后，一次性调用：
   ```bash
   platform task complete <task_id> --confirm-json '{"user_name":"<称呼>","company_name":"<公司名>"}'
   ```
5. 禁止向老板解释 `JSON Schema`、`租约`、`Seed Agent` 等内部术语。
