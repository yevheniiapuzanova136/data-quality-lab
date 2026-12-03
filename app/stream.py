"""Validation and quality assessment of individual web analytics events received as JSON.

This module supports the second ingestion scenario of the system: a website or another
application sends events directly to POST /api/events instead of exporting them to CSV.
Each event is checked against the same events schema, rules and thresholds that the CSV
analysis uses, so both scenarios report the same rule codes and explanations.

The module is independent of HTTP and storage: `validate_events()` receives the parsed
JSON payload plus the context it needs (identifiers and values already accepted) and
returns a `BatchResult`. Persisting results is the job of `EventRepository`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

import numpy as np
import pandas as pd

from . import config
from .anomalies import fit_outlier_model
from .config import ANOMALY, CRITICAL, WARNING

SCHEMA = config.EVENTS
TEXT_FIELDS = ("event_id", "event_type", "user_id", "object_id", "timestamp")
KNOWN_FIELDS = frozenset(SCHEMA.all_columns)


class PayloadError(ValueError):
    """The request body cannot be processed at all (HTTP 400 or 413)."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class EventFinding:
    severity: str
    rule: str
    field: str | None
    value: str | None
    message: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "rule": self.rule,
            "field": self.field,
            "value": self.value,
            "message": self.message,
        }


@dataclass
class EventResult:
    index: int
    event_id: str | None
    event_type: str | None
    event_time: str | None  # normalised ISO 8601 UTC, if the timestamp is valid
    value: float | None
    findings: list[EventFinding] = field(default_factory=list)

    @property
    def status(self) -> str:
        severities = {f.severity for f in self.findings}
        if CRITICAL in severities:
            return "rejected"
        if severities:
            return "accepted_with_warnings"
        return "accepted"

    @property
    def accepted(self) -> bool:
        return self.status != "rejected"

    def sorted_findings(self) -> list[EventFinding]:
        order = {s: i for i, s in enumerate(config.SEVERITIES)}
        return sorted(self.findings, key=lambda f: order[f.severity])

    def count(self, severity: str) -> int:
        return sum(1 for f in self.findings if f.severity == severity)

    def as_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "event_id": self.event_id,
            "event_type": self.event_type,
            "status": self.status,
            "findings": [f.as_dict() for f in self.sorted_findings()],
        }


@dataclass
class Counter:
    checked: int = 0
    passed: int = 0

    def add(self, ok: bool) -> None:
        self.checked += 1
        self.passed += int(ok)

    def percent(self) -> float | None:
        return round(100.0 * self.passed / self.checked, 2) if self.checked else None


@dataclass
class BatchResult:
    results: list[EventResult]
    dimensions: dict[str, Counter]

    @property
    def received(self) -> int:
        return len(self.results)

    @property
    def accepted(self) -> int:
        return sum(r.accepted for r in self.results)

    @property
    def rejected(self) -> int:
        return self.received - self.accepted

    @property
    def quality_score(self) -> float:
        # Same definition as for CSV scans: share of records without a critical finding,
        # truncated (not rounded) to two decimals.
        return math.floor(10_000 * self.accepted / self.received) / 100 if self.received else 100.0

    def counts(self) -> dict[str, int]:
        return {s: sum(r.count(s) for r in self.results) for s in config.SEVERITIES}

    def as_dict(self) -> dict[str, Any]:
        return {
            "received": self.received,
            "accepted": self.accepted,
            "rejected": self.rejected,
            "quality_score": self.quality_score,
            "counts": self.counts(),
            "dimensions": {k: v.percent() for k, v in self.dimensions.items()},
            "results": [r.as_dict() for r in self.results],
        }


def _short(value: Any, limit: int = 80) -> str:
    text = value if isinstance(value, str) else repr(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def parse_timestamp(text: str) -> datetime | None:
    """ISO 8601 parsing identical to the CSV rule: offsets converted, naive values taken as UTC."""
    parsed = pd.to_datetime(pd.Series([text.strip()]), format="ISO8601", utc=True, errors="coerce").iat[0]
    return None if pd.isna(parsed) else parsed.to_pydatetime()


def parse_number(raw: Any) -> float | None:
    """A JSON number, or a string holding a number with a decimal point. Booleans are not numbers."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        number = float(raw)
    elif isinstance(raw, str):
        try:
            number = float(raw.strip())
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def normalise_payload(payload: Any) -> list[Any]:
    """Accept one event object or a non-empty array of up to MAX_EVENTS_PER_REQUEST events."""
    if isinstance(payload, dict):
        return [payload]
    if isinstance(payload, list):
        if not payload:
            raise PayloadError("The request contains an empty array; send at least one event.")
        if len(payload) > config.MAX_EVENTS_PER_REQUEST:
            raise PayloadError(
                f"A request may contain at most {config.MAX_EVENTS_PER_REQUEST} events; "
                f"this one contains {len(payload)}.",
                status_code=413,
            )
        return payload
    raise PayloadError("The request body must be a JSON object (one event) or an array of events.")


def validate_events(
    payload: Any,
    known_ids: Iterable[str] = (),
    history_values: Iterable[float] = (),
    now: datetime | None = None,
) -> BatchResult:
    """Validate a batch of events.

    known_ids: identifiers of events accepted earlier (duplicate check across requests).
    history_values: values of earlier accepted events (baseline for the outlier detector).
    """
    events = normalise_payload(payload)
    now = now or datetime.now(timezone.utc)
    future_limit = now + timedelta(minutes=config.EVENT_FUTURE_TOLERANCE_MINUTES)
    known = set(known_ids)
    seen_in_batch: dict[str, int] = {}
    dims = {name: Counter() for name in ("completeness", "uniqueness", "validity")}
    results: list[EventResult] = []

    for index, event in enumerate(events):
        result = EventResult(index=index, event_id=None, event_type=None, event_time=None, value=None)
        results.append(result)
        add = result.findings.append
        if not isinstance(event, dict):
            add(EventFinding(CRITICAL, "invalid_event", None, _short(event),
                             "The event must be a JSON object with named fields."))
            continue

        # unexpected fields: accepted, but reported so that the sender can fix its tracking code
        for name in sorted(set(event) - KNOWN_FIELDS):
            add(EventFinding(WARNING, "unexpected_field", name, _short(event[name]),
                             f"Field '{name}' is not part of the events schema and is ignored."))

        # types of text fields
        texts: dict[str, str | None] = {}
        for name in TEXT_FIELDS:
            raw = event.get(name)
            if raw is None:
                texts[name] = None
            elif isinstance(raw, str):
                texts[name] = raw
            else:
                texts[name] = None
                add(EventFinding(CRITICAL, "invalid_type", name, _short(raw),
                                 f"Field '{name}' must be a string, not {type(raw).__name__}."))

        # completeness of required fields
        for name in SCHEMA.required:
            filled = texts.get(name) is not None and texts[name].strip() != ""
            dims["completeness"].add(filled)
            if not filled and not (name in event and event[name] is not None and not isinstance(event[name], str)):
                add(EventFinding(CRITICAL, "missing_value", name, None,
                                 f"Required field '{name}' is missing or empty."))

        result.event_id = texts.get("event_id").strip() if texts.get("event_id") else None
        result.event_type = texts.get("event_type").strip() if texts.get("event_type") else None

        # identifiers with surrounding spaces
        for name in SCHEMA.identifier_columns:
            text = texts.get(name)
            if text and text != text.strip():
                add(EventFinding(WARNING, "untrimmed_identifier", name, text,
                                 f"Identifier '{name}' has leading or trailing spaces."))

        # uniqueness of the event identifier, within the request and across requests
        if result.event_id:
            if result.event_id in seen_in_batch:
                dims["uniqueness"].add(False)
                add(EventFinding(CRITICAL, "duplicate_id", "event_id", result.event_id,
                                 f"event_id '{result.event_id}' already appears in this request "
                                 f"(event {seen_in_batch[result.event_id] + 1})."))
            elif result.event_id in known:
                dims["uniqueness"].add(False)
                add(EventFinding(CRITICAL, "duplicate_id", "event_id", result.event_id,
                                 f"event_id '{result.event_id}' was already received earlier."))
            else:
                dims["uniqueness"].add(True)
                seen_in_batch[result.event_id] = index

        # timestamp
        ts_text = texts.get("timestamp")
        if ts_text and ts_text.strip():
            parsed = parse_timestamp(ts_text)
            dims["validity"].add(parsed is not None)
            if parsed is None:
                add(EventFinding(CRITICAL, "invalid_timestamp", "timestamp", ts_text,
                                 f"'{_short(ts_text)}' is not a valid ISO 8601 date and time."))
            else:
                result.event_time = parsed.isoformat().replace("+00:00", "Z")
                if parsed > future_limit:
                    add(EventFinding(WARNING, "future_timestamp", "timestamp", ts_text,
                                     f"The timestamp is more than {config.EVENT_FUTURE_TOLERANCE_MINUTES} "
                                     "minutes in the future; check the clock of the sender."))

        # optional numeric value
        if "value" in event and event["value"] is not None and event["value"] != "":
            number = parse_number(event["value"])
            dims["validity"].add(number is not None)
            if number is None:
                add(EventFinding(CRITICAL, "invalid_number", "value", _short(event["value"]),
                                 f"'{_short(event['value'])}' is not a finite number "
                                 "(use a JSON number or a decimal point)."))
            else:
                result.value = number

    # numeric outliers: the model is fitted on the values of previously accepted events together
    # with the valid values of this request, as the CSV detector fits it on all values of a file
    current = [r.value for r in results if r.value is not None and r.accepted]
    history = np.asarray([v for v in history_values if v is not None] + current, dtype=float)
    model = fit_outlier_model(history)
    if model.method != "none":
        for r in results:
            if r.value is None or not r.accepted:
                continue
            if r.value < model.lower or r.value > model.upper:
                side, bound = ("below the lower", model.lower) if r.value < model.lower else ("above the upper", model.upper)
                basis = (f"outer fence {bound:.2f} (Q1 = {model.q1:.2f}, Q3 = {model.q3:.2f}, k = 3)"
                         if model.method == "iqr" else
                         f"limit {bound:.2f} of the modified z-score fallback (median = {model.median:.2f})")
                r.findings.append(EventFinding(
                    ANOMALY, "numeric_outlier", "value", f"{r.value:g}",
                    f"Value {r.value:.2f} is {side} {basis}, based on {model.n} accepted values."))
    return BatchResult(results=results, dimensions=dims)
