"""Rule-based validation.

Every rule is a small class with the same interface (Strategy pattern). The engine
selects the rules that apply to a dataset type and runs them in sequence, so a
new rule can be added by writing one class and registering it below.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Iterable

import numpy as np
import pandas as pd

from . import config
from .config import CRITICAL, WARNING
from .models import FileResult, Finding

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def sheet_row(index: int) -> int:
    """Convert a 0-based data row index to the row number shown by spreadsheets."""
    return int(index) + 2


def short(value: object, limit: int = 120) -> str:
    text = str(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def record(result: FileResult, finding: Finding, row_index: int | None = None) -> None:
    """Store a finding, update totals and remember rows with critical findings."""
    key = (finding.severity, finding.rule)
    count = result.finding_totals.get(key, 0)
    result.finding_totals[key] = count + finding.affected_rows
    if finding.severity == CRITICAL and row_index is not None:
        result.critical_rows.add(int(row_index))
    if count < config.MAX_DETAILED_FINDINGS_PER_RULE:
        result.findings.append(finding)


def finalise(result: FileResult) -> None:
    """Add one aggregated finding for every rule whose detailed list was capped."""
    stored: dict[tuple[str, str], int] = {}
    for f in result.findings:
        stored[(f.severity, f.rule)] = stored.get((f.severity, f.rule), 0) + f.affected_rows
    for (severity, rule), total in result.finding_totals.items():
        hidden = total - stored.get((severity, rule), 0)
        if hidden > 0:
            result.findings.append(
                Finding(
                    severity=severity,
                    rule=rule,
                    dataset=result.parsed.dataset_type,
                    file_name=result.parsed.file_name,
                    message=(
                        f"{hidden} further findings of this rule are counted in the totals "
                        f"but not listed individually (limit {config.MAX_DETAILED_FINDINGS_PER_RULE} per rule)."
                    ),
                    affected_rows=hidden,
                )
            )


def blank_mask(series: pd.Series) -> pd.Series:
    return series.astype(str).str.strip() == ""


def parse_timestamps(series: pd.Series) -> pd.Series:
    """Parse ISO 8601 values to UTC; offsets are converted, naive values are taken as UTC."""
    return pd.to_datetime(
        series.astype(str).str.strip(), format="ISO8601", utc=True, errors="coerce"
    )


def parse_numbers(series: pd.Series) -> pd.Series:
    numbers = pd.to_numeric(series.astype(str).str.strip(), errors="coerce")
    return numbers.where(np.isfinite(numbers))


# ---------------------------------------------------------------------------
# Rule interface
# ---------------------------------------------------------------------------


class Rule(ABC):
    code: str = ""
    severity: str = CRITICAL
    description: str = ""

    @abstractmethod
    def applies_to(self, result: FileResult) -> bool: ...

    @abstractmethod
    def check(self, result: FileResult) -> None: ...

    def finding(
        self,
        result: FileResult,
        message: str,
        row_index: int | None = None,
        column: str | None = None,
        value: object | None = None,
    ) -> Finding:
        return Finding(
            severity=self.severity,
            rule=self.code,
            dataset=result.parsed.dataset_type,
            file_name=result.parsed.file_name,
            message=message,
            row_number=None if row_index is None else sheet_row(row_index),
            column=column,
            value=None if value is None else short(value),
        )


def _schema(result: FileResult) -> config.DatasetSchema | None:
    return config.SCHEMAS.get(result.parsed.dataset_type)


class KnownDatasetRule(Rule, ABC):
    def applies_to(self, result: FileResult) -> bool:
        return _schema(result) is not None


# ---------------------------------------------------------------------------
# Rules for recognised datasets
# ---------------------------------------------------------------------------


class MissingColumnRule(KnownDatasetRule):
    code = "missing_column"
    description = "A required column is absent from a file recognised by its name."

    def check(self, result: FileResult) -> None:
        missing = result.parsed.missing_columns
        if not missing:
            return
        rows = result.parsed.rows
        f = self.finding(
            result,
            f"Required column(s) absent: {', '.join(missing)}. Every row is counted as failing.",
            column=", ".join(missing),
        )
        f.affected_rows = rows
        record(result, f)
        result.all_rows_critical = True


class MissingValueRule(KnownDatasetRule):
    code = "missing_value"
    description = "A required field is empty."

    def check(self, result: FileResult) -> None:
        schema = _schema(result)
        frame = result.parsed.frame
        completeness = result.dimension("completeness")
        for column in schema.required:
            if column not in frame.columns:
                completeness.add(0, len(frame))
                continue
            blank = blank_mask(frame[column])
            completeness.add(int((~blank).sum()), len(frame))
            for idx in np.flatnonzero(blank.to_numpy()):
                record(
                    result,
                    self.finding(
                        result, f"Required field '{column}' is empty.", int(idx), column, ""
                    ),
                    int(idx),
                )


class DuplicateIdentifierRule(KnownDatasetRule):
    code = "duplicate_id"
    description = "An identifier that must be unique appears more than once."

    def check(self, result: FileResult) -> None:
        schema = _schema(result)
        frame = result.parsed.frame
        uniqueness = result.dimension("uniqueness")
        if schema.id_column not in frame.columns:
            return
        ids = frame[schema.id_column].astype(str).str.strip()
        present = ids != ""
        duplicated = ids.duplicated(keep="first") & present
        uniqueness.add(int(present.sum() - duplicated.sum()), int(present.sum()))
        if not duplicated.any():
            return
        first_seen = {}
        for idx, value in ids[present].items():
            first_seen.setdefault(value, idx)
        for idx in np.flatnonzero(duplicated.to_numpy()):
            value = ids.iat[idx]
            first = sheet_row(first_seen[value])
            record(
                result,
                self.finding(
                    result,
                    f"{schema.id_column} '{short(value, 60)}' already appears in row {first}.",
                    int(idx),
                    schema.id_column,
                    value,
                ),
                int(idx),
            )


class InvalidTimestampRule(KnownDatasetRule):
    code = "invalid_timestamp"
    description = "A timestamp is not a valid ISO 8601 date and time."

    def applies_to(self, result: FileResult) -> bool:
        schema = _schema(result)
        return bool(schema and schema.timestamp_column)

    def check(self, result: FileResult) -> None:
        column = _schema(result).timestamp_column
        frame = result.parsed.frame
        if column not in frame.columns:
            return
        raw = frame[column]
        filled = ~blank_mask(raw)
        parsed = parse_timestamps(raw)
        invalid = filled & parsed.isna()
        result.dimension("validity").add(int(filled.sum() - invalid.sum()), int(filled.sum()))
        for idx in np.flatnonzero(invalid.to_numpy()):
            record(
                result,
                self.finding(
                    result,
                    f"'{short(raw.iat[idx], 60)}' is not a valid ISO 8601 timestamp.",
                    int(idx),
                    column,
                    raw.iat[idx],
                ),
                int(idx),
            )


class InvalidNumberRule(KnownDatasetRule):
    code = "invalid_number"
    description = "A filled numeric field cannot be read as a finite number."

    def applies_to(self, result: FileResult) -> bool:
        schema = _schema(result)
        return bool(
            schema
            and schema.numeric_column
            and schema.numeric_column in result.parsed.frame.columns
        )

    def check(self, result: FileResult) -> None:
        column = _schema(result).numeric_column
        raw = result.parsed.frame[column]
        filled = ~blank_mask(raw)
        numbers = parse_numbers(raw)
        invalid = filled & numbers.isna()
        result.dimension("validity").add(int(filled.sum() - invalid.sum()), int(filled.sum()))
        for idx in np.flatnonzero(invalid.to_numpy()):
            record(
                result,
                self.finding(
                    result,
                    f"'{short(raw.iat[idx], 60)}' is not a valid number.",
                    int(idx),
                    column,
                    raw.iat[idx],
                ),
                int(idx),
            )


class UnsupportedStatusRule(KnownDatasetRule):
    code = "unsupported_status"
    description = "A status value is outside the list allowed for the dataset type."

    def applies_to(self, result: FileResult) -> bool:
        schema = _schema(result)
        return bool(
            schema and schema.status_column and schema.status_column in result.parsed.frame.columns
        )

    def check(self, result: FileResult) -> None:
        schema = _schema(result)
        raw = result.parsed.frame[schema.status_column]
        normalised = raw.astype(str).str.strip().str.lower()
        filled = normalised != ""
        invalid = filled & ~normalised.isin(schema.allowed_statuses)
        result.dimension("validity").add(int(filled.sum() - invalid.sum()), int(filled.sum()))
        allowed = ", ".join(sorted(schema.allowed_statuses))
        for idx in np.flatnonzero(invalid.to_numpy()):
            record(
                result,
                self.finding(
                    result,
                    f"Status '{short(raw.iat[idx], 40)}' is not supported (allowed: {allowed}).",
                    int(idx),
                    schema.status_column,
                    raw.iat[idx],
                ),
                int(idx),
            )


class NonCanonicalStatusRule(KnownDatasetRule):
    """Status values are compared case-insensitively and without surrounding spaces,
    so 'Approved' counts as valid. This rule reports such values as a warning, because
    a downstream system that compares exact strings would not recognise them."""

    code = "non_canonical_status"
    severity = WARNING
    description = "A supported status is written with non-standard letter case or surrounding spaces."

    def applies_to(self, result: FileResult) -> bool:
        schema = _schema(result)
        return bool(
            schema and schema.status_column and schema.status_column in result.parsed.frame.columns
        )

    def check(self, result: FileResult) -> None:
        schema = _schema(result)
        raw = result.parsed.frame[schema.status_column].astype(str)
        normalised = raw.str.strip().str.lower()
        flagged = normalised.isin(schema.allowed_statuses) & (raw != normalised)
        for idx in np.flatnonzero(flagged.to_numpy()):
            record(
                result,
                self.finding(
                    result,
                    f"Status '{short(raw.iat[idx], 40)}' is accepted as '{normalised.iat[idx]}', "
                    "but differs from the standard lower-case spelling.",
                    int(idx),
                    schema.status_column,
                    raw.iat[idx],
                ),
                int(idx),
            )


class UntrimmedIdentifierRule(KnownDatasetRule):
    code = "untrimmed_identifier"
    severity = WARNING
    description = "An identifier has leading or trailing spaces that can break joins."

    def check(self, result: FileResult) -> None:
        frame = result.parsed.frame
        for column in _schema(result).identifier_columns:
            if column not in frame.columns:
                continue
            raw = frame[column].astype(str)
            untrimmed = (raw != raw.str.strip()) & (raw.str.strip() != "")
            for idx in np.flatnonzero(untrimmed.to_numpy()):
                record(
                    result,
                    self.finding(
                        result,
                        f"Identifier in '{column}' has leading or trailing spaces.",
                        int(idx),
                        column,
                        repr(raw.iat[idx]),
                    ),
                    int(idx),
                )


# ---------------------------------------------------------------------------
# Rules for generic CSV files
# ---------------------------------------------------------------------------


class GenericRule(Rule, ABC):
    def applies_to(self, result: FileResult) -> bool:
        return result.parsed.dataset_type == config.GENERIC


class EmptyCellRule(GenericRule):
    code = "empty_cell"
    severity = WARNING
    description = "A cell of a generic CSV file is empty."

    def check(self, result: FileResult) -> None:
        frame = result.parsed.frame
        blank = frame.apply(blank_mask)
        result.dimension("completeness").add(int((~blank).to_numpy().sum()), int(blank.size))
        rows, cols = np.nonzero(blank.to_numpy())
        for r, c in zip(rows, cols):
            column = frame.columns[c]
            record(
                result,
                self.finding(result, f"Cell in column '{column}' is empty.", int(r), column, ""),
                int(r),
            )


class DuplicateRowRule(GenericRule):
    code = "duplicate_row"
    description = "A row of a generic CSV file repeats an earlier row exactly."

    def check(self, result: FileResult) -> None:
        frame = result.parsed.frame
        duplicated = frame.duplicated(keep="first")
        result.dimension("uniqueness").add(int(len(frame) - duplicated.sum()), len(frame))
        if not duplicated.any():
            return
        keys = frame.astype(str).agg("\x1f".join, axis=1)
        first_seen: dict[str, int] = {}
        for idx, key in keys.items():
            first_seen.setdefault(key, idx)
        for idx in np.flatnonzero(duplicated.to_numpy()):
            first = sheet_row(first_seen[keys.iat[idx]])
            record(
                result,
                self.finding(result, f"Row is an exact copy of row {first}.", int(idx)),
                int(idx),
            )


# ---------------------------------------------------------------------------
# Cross-file rules
# ---------------------------------------------------------------------------


class CrossFileRule(ABC):
    code: str = ""
    severity: str = CRITICAL
    description: str = ""

    @abstractmethod
    def check(self, results: list[FileResult]) -> None: ...


def _mapping_index(results: Iterable[FileResult]) -> dict[str, str] | None:
    """internal_id -> normalised status for all uploaded mapping files."""
    index: dict[str, str] = {}
    found = False
    for res in results:
        if res.parsed.dataset_type != "mapping" or "internal_id" not in res.parsed.frame.columns:
            continue
        found = True
        frame = res.parsed.frame
        ids = frame["internal_id"].astype(str).str.strip()
        statuses = (
            frame["status"].astype(str).str.strip().str.lower()
            if "status" in frame.columns
            else pd.Series([""] * len(frame))
        )
        for key, status in zip(ids, statuses):
            if key and key not in index:
                index[key] = status
    return index if found else None


class UnmappedIdentifierRule(CrossFileRule):
    code = "unmapped_identifier"
    description = "A filled events.object_id is absent from mapping.internal_id."

    def check(self, results: list[FileResult]) -> None:
        index = _mapping_index(results)
        if index is None:
            return
        for res in results:
            frame = res.parsed.frame
            if res.parsed.dataset_type != "events" or "object_id" not in frame.columns:
                continue
            ids = frame["object_id"].astype(str).str.strip()
            filled = ids != ""
            unmapped = filled & ~ids.isin(index.keys())
            res.dimension("consistency").add(int(filled.sum() - unmapped.sum()), int(filled.sum()))
            for idx in np.flatnonzero(unmapped.to_numpy()):
                record(
                    res,
                    Finding(
                        severity=self.severity,
                        rule=self.code,
                        dataset=res.parsed.dataset_type,
                        file_name=res.parsed.file_name,
                        row_number=sheet_row(idx),
                        column="object_id",
                        value=short(ids.iat[idx]),
                        message=f"object_id '{short(ids.iat[idx], 60)}' is absent from mapping.internal_id.",
                    ),
                    int(idx),
                )


class NonActiveMappingRule(CrossFileRule):
    code = "non_active_mapping"
    severity = WARNING
    description = "An event refers to an identifier whose mapping status is not active."

    def check(self, results: list[FileResult]) -> None:
        index = _mapping_index(results)
        if index is None:
            return
        for res in results:
            frame = res.parsed.frame
            if res.parsed.dataset_type != "events" or "object_id" not in frame.columns:
                continue
            ids = frame["object_id"].astype(str).str.strip()
            statuses = ids.map(index)
            # Only valid non-active statuses are reported here. An unsupported status is
            # already a critical finding of the mapping file and is not repeated for every
            # event that refers to it (this cascade was observed in test scenario S15).
            non_active = config.MAPPING.allowed_statuses - {"active"}
            flagged = statuses.isin(non_active)
            for idx in np.flatnonzero(flagged.to_numpy()):
                record(
                    res,
                    Finding(
                        severity=self.severity,
                        rule=self.code,
                        dataset=res.parsed.dataset_type,
                        file_name=res.parsed.file_name,
                        row_number=sheet_row(idx),
                        column="object_id",
                        value=short(ids.iat[idx]),
                        message=f"object_id '{short(ids.iat[idx], 60)}' is mapped with status '{statuses.iat[idx]}'.",
                    ),
                    int(idx),
                )


FILE_RULES: list[Rule] = [
    MissingColumnRule(),
    MissingValueRule(),
    DuplicateIdentifierRule(),
    InvalidTimestampRule(),
    InvalidNumberRule(),
    UnsupportedStatusRule(),
    NonCanonicalStatusRule(),
    UntrimmedIdentifierRule(),
    EmptyCellRule(),
    DuplicateRowRule(),
]

CROSS_FILE_RULES: list[CrossFileRule] = [
    UnmappedIdentifierRule(),
    NonActiveMappingRule(),
]


def rule_catalogue() -> list[dict[str, str]]:
    """Machine-readable list of rules used by the user interface and the report."""
    items = [
        {"code": r.code, "severity": r.severity, "description": r.description} for r in FILE_RULES
    ]
    items += [
        {"code": r.code, "severity": r.severity, "description": r.description}
        for r in CROSS_FILE_RULES
    ]
    items += [
        {
            "code": "numeric_outlier",
            "severity": config.ANOMALY,
            "description": "A numeric value lies beyond the outer interquartile-range fences.",
        },
        {
            "code": "volume_change",
            "severity": config.ANOMALY,
            "description": "A UTC day's record count is below 50 % or above 200 % of the median of the preceding seven days.",
        },
    ]
    return items
