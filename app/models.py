"""Domain objects shared by the analysis engine, storage and reporting layers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd


@dataclass
class Finding:
    """One result of a validation rule or an anomaly detector."""

    severity: str
    rule: str
    dataset: str
    file_name: str
    message: str
    row_number: int | None = None  # spreadsheet row: header = 1, first data row = 2
    column: str | None = None
    value: str | None = None
    affected_rows: int = 1  # >1 only for aggregated or file-level findings

    def as_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "rule": self.rule,
            "dataset": self.dataset,
            "file_name": self.file_name,
            "row_number": self.row_number,
            "column": self.column,
            "value": self.value,
            "message": self.message,
            "affected_rows": self.affected_rows,
        }


@dataclass
class ParsedFile:
    """A CSV file accepted by the ingestion layer and held in memory only."""

    file_name: str
    size_bytes: int
    frame: pd.DataFrame  # all cells kept as strings
    dataset_type: str = "generic"
    inference_method: str = "generic"  # columns | filename | generic
    missing_columns: tuple[str, ...] = ()

    @property
    def rows(self) -> int:
        return int(len(self.frame))

    @property
    def columns(self) -> int:
        return int(self.frame.shape[1])


@dataclass
class DimensionCounter:
    """Numerator and denominator of a quality dimension."""

    passed: int = 0
    checked: int = 0

    def add(self, passed: int, checked: int) -> None:
        self.passed += int(passed)
        self.checked += int(checked)

    @property
    def ratio(self) -> float | None:
        if self.checked == 0:
            return None
        return self.passed / self.checked


@dataclass
class FileResult:
    """Everything the engine derived from one uploaded file."""

    parsed: ParsedFile
    findings: list[Finding] = field(default_factory=list)
    finding_totals: dict[tuple[str, str], int] = field(
        default_factory=dict
    )  # (severity, rule) -> count
    critical_rows: set[int] = field(default_factory=set)  # 0-based data row indexes
    all_rows_critical: bool = False
    dimensions: dict[str, DimensionCounter] = field(default_factory=dict)
    daily_volume: list[dict[str, Any]] = field(default_factory=list)

    def dimension(self, name: str) -> DimensionCounter:
        if name not in self.dimensions:
            self.dimensions[name] = DimensionCounter()
        return self.dimensions[name]

    @property
    def rows_with_critical(self) -> int:
        if self.all_rows_critical:
            return self.parsed.rows
        return len(self.critical_rows)


@dataclass
class ScanResult:
    """Aggregated outcome of one scan."""

    files: list[FileResult]
    rows_analysed: int
    rows_with_critical: int
    quality_score: float | None
    dimensions: dict[str, float | None]
    counts: dict[str, int]
    duration_ms: int
    scan_id: int | None = None
    created_at: str | None = None
