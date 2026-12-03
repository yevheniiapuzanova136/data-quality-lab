"""Configuration of Data Quality Lab.

All limits, dataset schemas and statistical thresholds are collected here so that
they can be reviewed in one place and changed without touching the analysis code.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------------------
# Upload limits (NFR: bounded resource use for a single local user)
# ---------------------------------------------------------------------------
MAX_FILES_PER_SCAN = 5
MAX_FILE_BYTES = 6 * 1024 * 1024  # 6 MiB per file
MAX_SCAN_BYTES = 20 * 1024 * 1024  # 20 MiB per scan
MAX_DATA_ROWS = 40_000  # data rows per file (header excluded)
MAX_COLUMNS = 80  # columns per file

# Number of detailed findings stored per file and rule. Further findings of the
# same rule are summarised in one aggregated finding so that, for example, a
# generic file with many empty cells cannot flood the database.
MAX_DETAILED_FINDINGS_PER_RULE = 1_000

# Direct event ingestion (POST /api/events)
MAX_EVENTS_PER_REQUEST = 500  # events in one JSON request
MAX_EVENT_BODY_BYTES = 1024 * 1024  # 1 MiB request body
EVENT_LOG_RETENTION = 10_000  # most recent received events kept for duplicate checks and history
EVENT_FUTURE_TOLERANCE_MINUTES = 5  # timestamps further in the future are reported as a warning
EVENT_RECENT_LIMIT = 50  # results listed by GET /api/events
# Origins of other websites allowed to send events from a browser (CORS), comma-separated.
# Empty by default: only the application itself and non-browser clients can send events.
EVENT_ALLOWED_ORIGINS = tuple(
    o.strip() for o in os.environ.get("DQL_EVENT_ORIGINS", "").split(",") if o.strip()
)

# ---------------------------------------------------------------------------
# Statistical anomaly detection
# ---------------------------------------------------------------------------
OUTLIER_MIN_VALUES = 8  # minimum number of valid numeric values
OUTLIER_IQR_MULTIPLIER = 3.0  # outer fences: Q1 - 3*IQR and Q3 + 3*IQR
OUTLIER_FALLBACK_THRESHOLD = 3.5  # |modified z-score| limit used when IQR == 0
MEAN_AD_SCALE = 1.253314  # scales the mean absolute deviation to sigma

VOLUME_WINDOW_DAYS = 7  # length of the rolling baseline
VOLUME_MIN_BASELINE = 3  # baseline median needed before flagging
VOLUME_LOW_RATIO = 0.5  # flag when count < 50 % of the baseline
VOLUME_HIGH_RATIO = 2.0  # flag when count > 200 % of the baseline

# ---------------------------------------------------------------------------
# Severities
# ---------------------------------------------------------------------------
CRITICAL = "critical"
WARNING = "warning"
ANOMALY = "anomaly"
SEVERITIES = (CRITICAL, WARNING, ANOMALY)

# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------
DEFAULT_DB_PATH = Path(
    os.environ.get("DQL_DB_PATH", Path(__file__).resolve().parent.parent / "data" / "dql.sqlite3")
)
HISTORY_LIMIT = 20


@dataclass(frozen=True)
class DatasetSchema:
    """Expected structure of a recognised dataset type."""

    name: str
    label: str
    required: tuple[str, ...]
    optional: tuple[str, ...] = ()
    id_column: str | None = None
    timestamp_column: str | None = None
    numeric_column: str | None = None
    status_column: str | None = None
    allowed_statuses: frozenset[str] = field(default_factory=frozenset)
    identifier_columns: tuple[str, ...] = ()
    filename_hints: tuple[str, ...] = ()

    @property
    def all_columns(self) -> tuple[str, ...]:
        return self.required + self.optional


EVENTS = DatasetSchema(
    name="events",
    label="Events",
    required=("event_id", "event_type", "user_id", "timestamp"),
    optional=("object_id", "value"),
    id_column="event_id",
    timestamp_column="timestamp",
    numeric_column="value",
    identifier_columns=("event_id", "user_id", "object_id"),
    filename_hints=("event",),
)

POSTBACKS = DatasetSchema(
    name="postbacks",
    label="Postbacks",
    required=("postback_id", "click_id", "status", "timestamp"),
    optional=("amount",),
    id_column="postback_id",
    timestamp_column="timestamp",
    numeric_column="amount",
    status_column="status",
    allowed_statuses=frozenset({"approved", "pending", "rejected"}),
    identifier_columns=("postback_id", "click_id"),
    filename_hints=("postback", "conversion"),
)

MAPPING = DatasetSchema(
    name="mapping",
    label="Identifier mapping",
    required=("internal_id", "external_id", "status"),
    optional=("object_name", "project"),
    id_column="internal_id",
    status_column="status",
    allowed_statuses=frozenset({"active", "paused", "archived"}),
    identifier_columns=("internal_id", "external_id"),
    filename_hints=("mapping", "map", "reference"),
)

GENERIC = "generic"

SCHEMAS: dict[str, DatasetSchema] = {s.name: s for s in (EVENTS, POSTBACKS, MAPPING)}
