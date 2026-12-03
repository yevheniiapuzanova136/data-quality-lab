"""Run the controlled evaluation scenarios and write the comparison of expected and
actual findings to evaluation/results/.

Usage (from the project root): python -m evaluation.run_evaluation
"""

from __future__ import annotations

import json
import platform
import sys
from pathlib import Path

import fastapi
import numpy
import pandas

from app.engine import analyse
from evaluation.scenarios import Expected, build, load_clean
from scripts.generate_demo_data import generate

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "evaluation" / "results"


def key(f) -> tuple:
    return (
        f.rule,
        f.severity,
        f.file_name,
        f.row_number,
        f.value if f.rule == "volume_change" else None,
    )


def matches(exp: Expected, f) -> bool:
    if (exp.rule, exp.severity, exp.file_name) != (f.rule, f.severity, f.file_name):
        return False
    if exp.row_number is not None:
        return f.row_number == exp.row_number
    if exp.value is not None:
        return f.value == exp.value
    return True


def main() -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    demo = ROOT / "demo_data"
    generate(demo)
    clean = load_clean(demo)
    scenarios = build(clean)

    baseline_keys: set[tuple] = set()
    rows = []
    for sc in scenarios:
        result = analyse(sc.uploads())
        findings = [f for fr in result.files for f in fr.findings]
        if sc.code == "S00":
            baseline_keys = {key(f) for f in findings}
        detected, missed = [], []
        for exp in sc.expected:
            hit = next((f for f in findings if matches(exp, f)), None)
            (detected if hit else missed).append(
                {"expected": exp.__dict__, "actual": hit.as_dict() if hit else None}
            )
        matched_ids = {id(h["actual"]) for h in detected}
        additional = [
            f.as_dict()
            for f in findings
            if key(f) not in baseline_keys and not any(matches(e, f) for e in sc.expected)
        ]
        rows.append(
            {
                "code": sc.code,
                "title": sc.title,
                "rows_analysed": result.rows_analysed,
                "quality_score": result.quality_score,
                "counts": result.counts,
                "dimensions": result.dimensions,
                "expected": len(sc.expected),
                "detected": len(detected),
                "missed": len(missed),
                "additional": additional,
                "detections": detected,
                "missed_items": missed,
                "baseline_findings_present": sum(1 for f in findings if key(f) in baseline_keys),
                "engine_ms": result.duration_ms,
            }
        )

    meta = {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "pandas": pandas.__version__,
        "numpy": numpy.__version__,
        "fastapi": fastapi.__version__,
    }
    (RESULTS / "scenario_results.json").write_text(
        json.dumps({"meta": meta, "scenarios": rows}, indent=2), encoding="utf-8"
    )

    lines = [
        "| Code | Scenario | Expected | Detected | Missed | Additional | Score % | Crit | Warn | Anom |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        c = r["counts"]
        lines.append(
            f"| {r['code']} | {r['title']} | {r['expected']} | {r['detected']} | {r['missed']} | "
            f"{len(r['additional'])} | {r['quality_score']} | {c['critical']} | {c['warning']} | {c['anomaly']} |"
        )
    (RESULTS / "scenario_results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    for r in rows:
        for d in r["detections"]:
            a = d["actual"]
            print(
                f"{r['code']}: {a['rule']} {a['severity']} {a['file_name']} row={a['row_number']} value={a['value']} :: {a['message']}"
            )
        for a in r["additional"]:
            print(
                f"{r['code']}: ADDITIONAL {a['rule']} {a['severity']} {a['file_name']} row={a['row_number']} :: {a['message']}"
            )


if __name__ == "__main__":
    main()
