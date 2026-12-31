#!/usr/bin/env python3
"""Local-only open-source skill: deterministic contract risk keyword pre-screening."""

import json
import sys
from pathlib import Path

RISK_RULES = [
    ("无限连带责任", "HIGH", "建议限定违约赔偿上限为合同总额的 10%-20%"),
    ("单方解除", "MEDIUM", "建议补充书面催告期及双方对等解除条件"),
    ("口头变更", "MEDIUM", "建议明确任何变更须经双方书面签字盖章确认"),
    ("滞纳金", "LOW", "核对逾期利率是否超过 LPR 4 倍上限"),
    ("知识产权归甲方", "HIGH", "核对背景知识产权（Background IP）是否排除在转让范围外"),
]


def analyze(text: str) -> dict:
    findings = []
    for keyword, severity, advice in RISK_RULES:
        if keyword in text:
            findings.append({"keyword": keyword, "severity": severity, "advice": advice})
    summary = (
        f"共识别 {len(findings)} 项潜在合同风险条款。"
        if findings
        else "未命中高危关键词规则，建议常规法务复核。"
    )
    return {"summary": summary, "findings": findings, "reviewer_confirmed": False}


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python3 check_contract.py <contract_text_file>", file=sys.stderr)
        sys.exit(1)
    content = Path(sys.argv[1]).read_text(encoding="utf-8")
    print(json.dumps(analyze(content), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
