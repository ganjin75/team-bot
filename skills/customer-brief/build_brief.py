#!/usr/bin/env python3
"""Local customer/supplier due-diligence brief generator (zero network, stdlib only)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

RISK_RULES: list[tuple[str, str, str]] = [
    ("账期", "MEDIUM", "出现账期/回款周期信息，建议约定逾期违约金及分阶段付款。"),
    ("垫资", "HIGH", "涉及垫资/先货后款，建议核查对方近一年涉诉与履约口碑。"),
    ("独家", "MEDIUM", "涉及独家合作/排他约束，建议限定地域、期限与最低采购量。"),
    ("诉讼", "HIGH", "文本提及诉讼/仲裁/纠纷，建议重点核查被执行记录与经营异常。"),
    ("成立", "LOW", "核实企业成立年限、实缴资本与核心股东背景是否匹配订单规模。"),
    ("预付款", "MEDIUM", "核查预付款比例、发票开具节点及违约退款路径。"),
]

DEFAULT_CHECKLIST = [
    "核验统一社会信用代码、经营状态、参保人数与实际办公地址",
    "核查裁判文书、被执行人、失信名单与环保/税务行政处罚",
    "交叉验证 1-2 家现有客户或同业校友的真实回款/履约口碑",
    "确认决策人、签章授权链与对公收款账户一致性",
]

DEFAULT_QUESTIONS = [
    "贵司当前同类订单的标准交付周期和售后响应机制是什么？",
    "过去 12 个月最大合作客户的续约情况与典型验收标准是什么？",
    "本次合作的付款节点、开票要求以及异常延期如何处理？",
]


def build_brief(text: str) -> dict[str, object]:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    subject = lines[0][:80] if lines else "未命名对象"
    risk_flags = [
        {"keyword": kw, "severity": sev, "advice": advice}
        for kw, sev, advice in RISK_RULES
        if kw in text
    ]
    return {
        "subject": subject,
        "summary": (
            f"本地背调简报：{subject}，共识别 {len(risk_flags)} 条风险关注点；"
            "数据仅在本地处理，未外发。"
        ),
        "risk_flags": risk_flags,
        "due_diligence_checklist": DEFAULT_CHECKLIST,
        "first_meeting_questions": DEFAULT_QUESTIONS,
    }


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: python3 build_brief.py <notes.txt>", file=sys.stderr)
        return 1
    path = Path(sys.argv[1])
    if not path.is_file():
        print(f"File not found: {path}", file=sys.stderr)
        return 1
    result = build_brief(path.read_text(encoding="utf-8", errors="replace"))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
