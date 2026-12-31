# 多供应商报价异常核验 (`skl_quote_compare`)

- **适用场景**：将多家供应商报价单整理为本地 CSV（列：`item,vendor,unit_price,qty,lead_days`），零外发快速找出最低总价、偏高异常项与议价筹码。
- **运行方式**：
  ```bash
  python3 compare_quotes.py path/to/quotes.csv
  ```
- **开源协议**：MIT（由校友会平台维护人员审核发布）。
