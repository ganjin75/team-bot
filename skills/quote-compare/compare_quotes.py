#!/usr/bin/env python3
"""Local vendor quote comparison & anomaly detector (zero network, stdlib only)."""

from __future__ import annotations

import csv
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path


def compare_quotes(csv_path: Path, outlier_ratio: float = 0.15) -> dict[str, object]:
    by_item: dict[str, list[dict[str, object]]] = defaultdict(list)
    totals_by_vendor: dict[str, float] = defaultdict(float)

    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            item = (row.get("item") or "").strip()
            vendor = (row.get("vendor") or "").strip()
            if not item or not vendor:
                continue
            unit_price = float(row["unit_price"])
            qty = float(row.get("qty") or 1)
            lead_days = int(float(row.get("lead_days") or 0))
            totals_by_vendor[vendor] += unit_price * qty
            by_item[item].append(
                {
                    "vendor": vendor,
                    "unit_price": unit_price,
                    "qty": qty,
                    "line_total": round(unit_price * qty, 2),
                    "lead_days": lead_days,
                }
            )

    item_analysis: list[dict[str, object]] = []
    outliers: list[dict[str, object]] = []
    best_split_total = 0.0

    for item, quotes in by_item.items():
        prices = [float(q["unit_price"]) for q in quotes]
        low = min(quotes, key=lambda q: float(q["unit_price"]))
        median_price = statistics.median(prices)
        best_split_total += float(low["line_total"])

        item_analysis.append(
            {
                "item": item,
                "lowest_vendor": low["vendor"],
                "lowest_unit_price": low["unit_price"],
                "median_unit_price": round(median_price, 2),
                "quotes_count": len(quotes),
            }
        )
        for q in quotes:
            price = float(q["unit_price"])
            if median_price > 0 and (price - median_price) / median_price > outlier_ratio:
                pct = round((price - median_price) / median_price * 100, 1)
                outliers.append(
                    {
                        "item": item,
                        "vendor": q["vendor"],
                        "unit_price": price,
                        "median_unit_price": round(median_price, 2),
                        "above_median_pct": pct,
                        "severity": "HIGH" if pct >= 30 else "MEDIUM",
                    }
                )

    vendor_totals = sorted(
        ({"vendor": v, "total": round(t, 2)} for v, t in totals_by_vendor.items()),
        key=lambda x: x["total"],
    )
    return {
        "summary": (
            f"共核验 {len(by_item)} 项物料、{len(vendor_totals)} 家供应商，"
            f"发现 {len(outliers)} 条高于中位价 {int(outlier_ratio * 100)}% 以上的异常报价；"
            f"最优拆分总价 {round(best_split_total, 2)}。"
        ),
        "best_split_total": round(best_split_total, 2),
        "vendor_totals": vendor_totals,
        "item_analysis": item_analysis,
        "outliers": outliers,
    }


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: python3 compare_quotes.py <quotes.csv>", file=sys.stderr)
        return 1
    path = Path(sys.argv[1])
    if not path.is_file():
        print(f"File not found: {path}", file=sys.stderr)
        return 1
    print(json.dumps(compare_quotes(path), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
