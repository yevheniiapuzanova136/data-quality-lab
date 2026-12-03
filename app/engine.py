"""Analysis engine: the single entry point (Facade) used by the web layer."""

from __future__ import annotations

import math
import time

from . import config
from .anomalies import detect_numeric_outliers, detect_volume_changes
from .inference import infer_dataset_type
from .ingest import RawUpload, parse_batch
from .models import FileResult, ScanResult
from .rules import CROSS_FILE_RULES, FILE_RULES, finalise

DIMENSIONS = ("completeness", "uniqueness", "validity", "consistency")


def analyse(uploads: list[RawUpload]) -> ScanResult:
    started = time.perf_counter()
    parsed_files = [infer_dataset_type(p) for p in parse_batch(uploads)]
    results = [FileResult(parsed=p) for p in parsed_files]

    for result in results:
        for rule in FILE_RULES:
            if rule.applies_to(result):
                rule.check(result)
    for rule in CROSS_FILE_RULES:
        rule.check(results)
    for result in results:
        detect_numeric_outliers(result)
        detect_volume_changes(result)
        finalise(result)
        result.findings.sort(
            key=lambda f: (config.SEVERITIES.index(f.severity), f.rule, f.row_number or 0)
        )

    return summarise(results, started)


def summarise(results: list[FileResult], started: float) -> ScanResult:
    rows = sum(r.parsed.rows for r in results)
    failing = sum(r.rows_with_critical for r in results)
    # The score is truncated, not rounded, so that 100.00 is shown only when no row has
    # a critical finding (rounding hid single critical rows in large scans, see test S01).
    score = None if rows == 0 else math.floor(10000.0 * (rows - failing) / rows) / 100.0

    dimensions: dict[str, float | None] = {}
    for name in DIMENSIONS:
        passed = sum(r.dimensions[name].passed for r in results if name in r.dimensions)
        checked = sum(r.dimensions[name].checked for r in results if name in r.dimensions)
        dimensions[name] = None if checked == 0 else round(100.0 * passed / checked, 2)

    counts = {severity: 0 for severity in config.SEVERITIES}
    for r in results:
        for (severity, _rule), n in r.finding_totals.items():
            counts[severity] += n

    return ScanResult(
        files=results,
        rows_analysed=rows,
        rows_with_critical=failing,
        quality_score=score,
        dimensions=dimensions,
        counts=counts,
        duration_ms=int(round((time.perf_counter() - started) * 1000)),
    )
