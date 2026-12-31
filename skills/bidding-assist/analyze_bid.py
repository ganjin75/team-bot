#!/usr/bin/env python3
"""Local-only open-source skill: bidding document completeness checklist."""

import json
import sys
from pathlib import Path

REQUIRED_SECTIONS = [
    "营业执照",
    "法定代表人授权书",
    "报价一览表",
    "技术偏离表",
    "售后服务承诺",
]


def analyze(text: str) -> dict:
    missing = [sec for sec in REQUIRED_SECTIONS if sec not in text]
    findings = [
        {"section": sec, "severity": "HIGH", "advice": f"标书正文未检索到『{sec}』，请核实是否遗漏"}
        for sec in missing
    ]
    summary = (
        f"缺少 {len(missing)} 项常见必备章节：{', '.join(missing)}"
        if missing
        else "常见必备章节均已覆盖，可进入最终盖章核验。"
    )
    return {"summary": summary, "findings": findings, "reviewer_confirmed": False}


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python3 analyze_bid.py <bid_text_file>", file=sys.stderr)
        sys.exit(1)
    content = Path(sys.argv[1]).read_text(encoding="utf-8")
    print(json.dumps(analyze(content), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
