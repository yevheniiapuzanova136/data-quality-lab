"""SQLite persistence of scan metadata and derived findings (Repository pattern).

Raw uploaded rows are never stored. Only the values quoted in findings are kept,
because the analyst needs them to locate a problem in the source file.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from . import config
from .models import ScanResult

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS scan (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at       TEXT    NOT NULL,
    file_count       INTEGER NOT NULL CHECK (file_count BETWEEN 1 AND 5),
    rows_analysed    INTEGER NOT NULL CHECK (rows_analysed >= 0),
    rows_failing     INTEGER NOT NULL CHECK (rows_failing >= 0),
    quality_score    REAL    CHECK (quality_score BETWEEN 0 AND 100),
    critical_count   INTEGER NOT NULL DEFAULT 0,
    warning_count    INTEGER NOT NULL DEFAULT 0,
    anomaly_count    INTEGER NOT NULL DEFAULT 0,
    completeness     REAL,
    uniqueness       REAL,
    validity         REAL,
    consistency      REAL,
    duration_ms      INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS scan_file (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id          INTEGER NOT NULL REFERENCES scan(id) ON DELETE CASCADE,
    position         INTEGER NOT NULL,
    file_name        TEXT    NOT NULL,
    dataset_type     TEXT    NOT NULL CHECK (dataset_type IN ('events','postbacks','mapping','generic')),
    inference_method TEXT    NOT NULL CHECK (inference_method IN ('columns','filename','generic')),
    size_bytes       INTEGER NOT NULL,
    row_count        INTEGER NOT NULL,
    column_count     INTEGER NOT NULL,
    rows_failing     INTEGER NOT NULL,
    daily_volume     TEXT    NOT NULL DEFAULT '[]',
    UNIQUE (scan_id, position)
);
CREATE TABLE IF NOT EXISTS finding (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id          INTEGER NOT NULL REFERENCES scan(id) ON DELETE CASCADE,
    file_id          INTEGER NOT NULL REFERENCES scan_file(id) ON DELETE CASCADE,
    severity         TEXT    NOT NULL CHECK (severity IN ('critical','warning','anomaly')),
    rule             TEXT    NOT NULL,
    row_number       INTEGER,
    column_name      TEXT,
    value            TEXT,
    message          TEXT    NOT NULL,
    affected_rows    INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS rule_total (
    file_id          INTEGER NOT NULL REFERENCES scan_file(id) ON DELETE CASCADE,
    severity         TEXT    NOT NULL,
    rule             TEXT    NOT NULL,
    total            INTEGER NOT NULL,
    PRIMARY KEY (file_id, severity, rule)
);
CREATE INDEX IF NOT EXISTS idx_finding_scan ON finding(scan_id, severity, rule);
-- Events received through POST /api/events. The full event body is not stored: only the
-- identifier, type, event time and value needed for duplicate checks, the outlier baseline
-- and the history, together with the validation result.
CREATE TABLE IF NOT EXISTS event_log (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    received_at      TEXT    NOT NULL,
    request_no       INTEGER NOT NULL,
    event_id         TEXT,
    event_type       TEXT,
    event_time       TEXT,
    value            REAL,
    status           TEXT    NOT NULL CHECK (status IN ('accepted','accepted_with_warnings','rejected')),
    critical_count   INTEGER NOT NULL DEFAULT 0,
    warning_count    INTEGER NOT NULL DEFAULT 0,
    anomaly_count    INTEGER NOT NULL DEFAULT 0,
    findings         TEXT    NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_event_log_event_id ON event_log(event_id, status);
"""


class ScanRepository:
    def __init__(self, path: Path | str = config.DEFAULT_DB_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as con:
            con.executescript(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        try:
            yield con
            con.commit()
        finally:
            con.close()

    # -- write -------------------------------------------------------------
    def save(self, result: ScanResult) -> int:
        created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        d = result.dimensions
        with self._connect() as con:
            cur = con.execute(
                """INSERT INTO scan (created_at, file_count, rows_analysed, rows_failing, quality_score,
                       critical_count, warning_count, anomaly_count, completeness, uniqueness, validity,
                       consistency, duration_ms)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    created,
                    len(result.files),
                    result.rows_analysed,
                    result.rows_with_critical,
                    result.quality_score,
                    result.counts[config.CRITICAL],
                    result.counts[config.WARNING],
                    result.counts[config.ANOMALY],
                    d.get("completeness"),
                    d.get("uniqueness"),
                    d.get("validity"),
                    d.get("consistency"),
                    result.duration_ms,
                ),
            )
            scan_id = int(cur.lastrowid)
            for position, fr in enumerate(result.files):
                p = fr.parsed
                cur = con.execute(
                    """INSERT INTO scan_file (scan_id, position, file_name, dataset_type, inference_method,
                           size_bytes, row_count, column_count, rows_failing, daily_volume)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        scan_id,
                        position,
                        p.file_name,
                        p.dataset_type,
                        p.inference_method,
                        p.size_bytes,
                        p.rows,
                        p.columns,
                        fr.rows_with_critical,
                        json.dumps(fr.daily_volume),
                    ),
                )
                file_id = int(cur.lastrowid)
                con.executemany(
                    """INSERT INTO finding (scan_id, file_id, severity, rule, row_number, column_name, value,
                           message, affected_rows) VALUES (?,?,?,?,?,?,?,?,?)""",
                    [
                        (
                            scan_id,
                            file_id,
                            f.severity,
                            f.rule,
                            f.row_number,
                            f.column,
                            f.value,
                            f.message,
                            f.affected_rows,
                        )
                        for f in fr.findings
                    ],
                )
                con.executemany(
                    "INSERT INTO rule_total (file_id, severity, rule, total) VALUES (?,?,?,?)",
                    [(file_id, s, r, n) for (s, r), n in fr.finding_totals.items()],
                )
        result.scan_id, result.created_at = scan_id, created
        return scan_id

    # -- read --------------------------------------------------------------
    def list_scans(self, limit: int = config.HISTORY_LIMIT) -> list[dict[str, Any]]:
        with self._connect() as con:
            rows = con.execute(
                """SELECT s.*, (SELECT group_concat(file_name, ', ') FROM scan_file f WHERE f.scan_id = s.id) AS files
                   FROM scan s ORDER BY s.id DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_scan(self, scan_id: int) -> dict[str, Any] | None:
        with self._connect() as con:
            scan = con.execute("SELECT * FROM scan WHERE id = ?", (scan_id,)).fetchone()
            if scan is None:
                return None
            files = con.execute(
                "SELECT * FROM scan_file WHERE scan_id = ? ORDER BY position", (scan_id,)
            ).fetchall()
            totals = con.execute(
                """SELECT f.file_name, f.dataset_type, t.severity, t.rule, t.total
                   FROM rule_total t JOIN scan_file f ON f.id = t.file_id
                   WHERE f.scan_id = ?
                   ORDER BY CASE t.severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, f.position, t.rule""",
                (scan_id,),
            ).fetchall()
        out = dict(scan)
        out["files"] = []
        for f in files:
            item = dict(f)
            item["daily_volume"] = json.loads(item["daily_volume"])
            out["files"].append(item)
        out["rule_totals"] = [dict(t) for t in totals]
        return out

    def findings(
        self,
        scan_id: int,
        severity: str | None = None,
        rule: str | None = None,
        dataset: str | None = None,
        search: str | None = None,
        offset: int = 0,
        limit: int | None = 100,
    ) -> tuple[int, list[dict[str, Any]]]:
        where, params = ["fi.scan_id = ?"], [scan_id]
        if severity:
            where.append("fi.severity = ?")
            params.append(severity)
        if rule:
            where.append("fi.rule = ?")
            params.append(rule)
        if dataset:
            where.append("sf.dataset_type = ?")
            params.append(dataset)
        if search:
            where.append("(fi.message LIKE ? OR fi.value LIKE ? OR sf.file_name LIKE ?)")
            like = f"%{search}%"
            params += [like, like, like]
        clause = " AND ".join(where)
        base = f"FROM finding fi JOIN scan_file sf ON sf.id = fi.file_id WHERE {clause}"
        order = """ORDER BY CASE fi.severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END,
                   sf.position, fi.rule, fi.row_number"""
        with self._connect() as con:
            total = con.execute(f"SELECT COUNT(*) {base}", params).fetchone()[0]
            sql = f"""SELECT fi.id, fi.severity, fi.rule, sf.dataset_type AS dataset, sf.file_name, fi.row_number,
                             fi.column_name AS column, fi.value, fi.message, fi.affected_rows {base} {order}"""
            if limit is not None:
                sql += " LIMIT ? OFFSET ?"
                rows = con.execute(sql, params + [limit, offset]).fetchall()
            else:
                rows = con.execute(sql, params).fetchall()
        return int(total), [dict(r) for r in rows]


class EventRepository:
    """Storage of events received through POST /api/events (Repository pattern)."""

    def __init__(self, path: Path | str = config.DEFAULT_DB_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as con:
            con.executescript(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        try:
            yield con
            con.commit()
        finally:
            con.close()

    def known_ids(self, candidates: list[str]) -> set[str]:
        """Identifiers among the candidates that belong to events accepted earlier."""
        found: set[str] = set()
        ids = [c for c in candidates if c]
        with self._connect() as con:
            for start in range(0, len(ids), 500):
                chunk = ids[start : start + 500]
                marks = ",".join("?" * len(chunk))
                rows = con.execute(
                    f"SELECT DISTINCT event_id FROM event_log WHERE status != 'rejected' AND event_id IN ({marks})",
                    chunk,
                ).fetchall()
                found.update(r["event_id"] for r in rows)
        return found

    def history_values(self, limit: int = 1_000) -> list[float]:
        """Values of the most recent accepted events: the baseline of the outlier detector."""
        with self._connect() as con:
            rows = con.execute(
                "SELECT value FROM event_log WHERE status != 'rejected' AND value IS NOT NULL "
                "ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [r["value"] for r in rows]

    def save_batch(self, batch) -> int:
        """Store the results of one request in one transaction; returns the request number."""
        now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        with self._connect() as con:
            request_no = con.execute("SELECT COALESCE(MAX(request_no), 0) + 1 FROM event_log").fetchone()[0]
            con.executemany(
                "INSERT INTO event_log (received_at, request_no, event_id, event_type, event_time, value, "
                "status, critical_count, warning_count, anomaly_count, findings) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [
                    (
                        now, request_no, r.event_id, r.event_type, r.event_time, r.value, r.status,
                        r.count(config.CRITICAL), r.count(config.WARNING), r.count(config.ANOMALY),
                        json.dumps([f.as_dict() for f in r.sorted_findings()], ensure_ascii=False),
                    )
                    for r in batch.results
                ],
            )
            # bounded history: keep only the most recent events
            con.execute(
                "DELETE FROM event_log WHERE id <= (SELECT MAX(id) FROM event_log) - ?",
                (config.EVENT_LOG_RETENTION,),
            )
        return request_no

    def summary(self, limit: int = config.EVENT_RECENT_LIMIT) -> dict[str, Any]:
        with self._connect() as con:
            t = con.execute(
                "SELECT COUNT(*) AS received, "
                "COALESCE(SUM(status != 'rejected'), 0) AS accepted, "
                "COALESCE(SUM(status = 'rejected'), 0) AS rejected, "
                "COALESCE(SUM(status = 'accepted_with_warnings'), 0) AS with_warnings, "
                "COALESCE(SUM(critical_count), 0) AS critical, COALESCE(SUM(warning_count), 0) AS warning, "
                "COALESCE(SUM(anomaly_count), 0) AS anomaly, COUNT(DISTINCT request_no) AS requests "
                "FROM event_log"
            ).fetchone()
            recent = con.execute(
                "SELECT received_at, request_no, event_id, event_type, event_time, value, status, findings "
                "FROM event_log ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            rules: dict[str, int] = {}
            for row in con.execute("SELECT findings FROM event_log WHERE findings != '[]'"):
                for f in json.loads(row["findings"]):
                    rules[f["rule"]] = rules.get(f["rule"], 0) + 1
        received = t["received"]
        score = (int(10_000 * t["accepted"] / received) / 100) if received else None
        return {
            "received": received,
            "accepted": t["accepted"],
            "rejected": t["rejected"],
            "accepted_with_warnings": t["with_warnings"],
            "requests": t["requests"],
            "quality_score": score,
            "counts": {"critical": t["critical"], "warning": t["warning"], "anomaly": t["anomaly"]},
            "findings_by_rule": dict(sorted(rules.items(), key=lambda kv: -kv[1])),
            "recent": [
                {**{k: r[k] for k in r.keys() if k != "findings"}, "findings": json.loads(r["findings"])}
                for r in recent
            ],
        }

    def clear(self) -> int:
        with self._connect() as con:
            return con.execute("DELETE FROM event_log").rowcount
