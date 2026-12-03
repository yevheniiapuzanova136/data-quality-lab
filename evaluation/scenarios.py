"""Controlled evaluation scenarios.

Each scenario copies the clean demonstration dataset and injects one known defect.
The expected finding (rule, severity, file and row or day) is stated next to the
defect, so the actual scanner output can be compared with it automatically.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from datetime import timedelta

import numpy as np
import pandas as pd

from app.ingest import RawUpload


@dataclass
class Expected:
    rule: str
    severity: str
    file_name: str
    row_number: int | None = None  # spreadsheet row (header = 1)
    value: str | None = None  # used for day-level volume findings


@dataclass
class Scenario:
    code: str
    title: str
    files: dict[str, pd.DataFrame]
    expected: list[Expected] = field(default_factory=list)

    def uploads(self) -> list[RawUpload]:
        out = []
        for name, frame in self.files.items():
            buffer = io.StringIO()
            frame.to_csv(buffer, index=False, lineterminator="\n")
            out.append(RawUpload(name, buffer.getvalue().encode("utf-8")))
        return out


def sheet_row(index: int) -> int:
    return index + 2


def load_clean(directory) -> dict[str, pd.DataFrame]:
    names = ["events.csv", "postbacks.csv", "mapping.csv", "campaign_costs.csv"]
    return {n: pd.read_csv(directory / n, dtype=str, keep_default_na=False) for n in names}


def build(clean: dict[str, pd.DataFrame]) -> list[Scenario]:
    def copy() -> dict[str, pd.DataFrame]:
        return {k: v.copy() for k, v in clean.items()}

    scenarios: list[Scenario] = [Scenario("S00", "Clean baseline", copy())]
    ev = clean["events"] if "events" in clean else clean["events.csv"]
    purchases = ev.index[ev["event_type"] == "purchase"].to_numpy()

    f = copy()
    f["events.csv"].loc[2000, "event_id"] = f["events.csv"].loc[100, "event_id"]
    scenarios.append(
        Scenario(
            "S01",
            "Duplicate event identifier",
            f,
            [Expected("duplicate_id", "critical", "events.csv", sheet_row(2000))],
        )
    )

    f = copy()
    f["events.csv"].loc[500, "timestamp"] = "2026-09-31T10:00:00Z"
    scenarios.append(
        Scenario(
            "S02",
            "Invalid timestamp (31 September)",
            f,
            [Expected("invalid_timestamp", "critical", "events.csv", sheet_row(500))],
        )
    )

    idx = int(ev.index[(ev["object_id"] != "")][750])
    f = copy()
    f["events.csv"].loc[idx, "object_id"] = "OBJ-099"
    scenarios.append(
        Scenario(
            "S03",
            "Event refers to an identifier absent from the mapping",
            f,
            [Expected("unmapped_identifier", "critical", "events.csv", sheet_row(idx))],
        )
    )

    f = copy()
    f["postbacks.csv"].loc[300, "status"] = "approved_manual"
    scenarios.append(
        Scenario(
            "S04",
            "Unsupported postback status",
            f,
            [Expected("unsupported_status", "critical", "postbacks.csv", sheet_row(300))],
        )
    )

    f = copy()
    f["postbacks.csv"].loc[120, "click_id"] = ""
    scenarios.append(
        Scenario(
            "S05",
            "Missing required click identifier",
            f,
            [Expected("missing_value", "critical", "postbacks.csv", sheet_row(120))],
        )
    )

    p = int(purchases[10])
    f = copy()
    f["events.csv"].loc[p, "value"] = "12,50"
    scenarios.append(
        Scenario(
            "S06",
            "Numeric value with a decimal comma",
            f,
            [Expected("invalid_number", "critical", "events.csv", sheet_row(p))],
        )
    )

    f = copy()
    m = f["mapping.csv"]
    dup = m.iloc[[4]].copy()
    dup["external_id"] = "EXT-00001"
    f["mapping.csv"] = pd.concat([m, dup], ignore_index=True)
    scenarios.append(
        Scenario(
            "S07",
            "Duplicate internal identifier in the mapping",
            f,
            [Expected("duplicate_id", "critical", "mapping.csv", sheet_row(len(m)))],
        )
    )

    f = copy()
    f["events.csv"].loc[900, "user_id"] = " " + f["events.csv"].loc[900, "user_id"]
    scenarios.append(
        Scenario(
            "S08",
            "Identifier with a leading space",
            f,
            [Expected("untrimmed_identifier", "warning", "events.csv", sheet_row(900))],
        )
    )

    paused = (
        clean["mapping.csv"].loc[clean["mapping.csv"]["status"] == "paused", "internal_id"].iloc[0]
    )
    idx = int(ev.index[(ev["object_id"] != "")][1000])
    f = copy()
    f["events.csv"].loc[idx, "object_id"] = paused
    scenarios.append(
        Scenario(
            "S09",
            "Event refers to a paused mapping entry",
            f,
            [Expected("non_active_mapping", "warning", "events.csv", sheet_row(idx))],
        )
    )

    targets = [int(purchases[i]) for i in (50, 150, 250)]
    f = copy()
    for t, v in zip(targets, ("2150.00", "1875.40", "3020.99")):
        f["events.csv"].loc[t, "value"] = v
    scenarios.append(
        Scenario(
            "S10",
            "Three extreme purchase values",
            f,
            [Expected("numeric_outlier", "anomaly", "events.csv", sheet_row(t)) for t in targets],
        )
    )

    f = copy()
    e = f["events.csv"]
    day = "2026-09-20"
    on_day = e.index[e["timestamp"].str.startswith(day)].to_numpy()
    drop = on_day[: int(len(on_day) * 0.7)]
    f["events.csv"] = e.drop(index=drop).reset_index(drop=True)
    scenarios.append(
        Scenario(
            "S11",
            "Collection gap: 70 % of one day's events removed",
            f,
            [Expected("volume_change", "anomaly", "events.csv", None, day)],
        )
    )

    f = copy()
    e = f["events.csv"]
    day = "2026-09-24"
    extra = e[e["timestamp"].str.startswith(day)].copy()
    extra = pd.concat([extra, extra.iloc[: int(len(extra) * 0.6)]], ignore_index=True)
    extra["event_id"] = [f"EV-9{i:06d}" for i in range(len(extra))]
    f["events.csv"] = pd.concat([e, extra], ignore_index=True)
    scenarios.append(
        Scenario(
            "S12",
            "Traffic spike: 2.6 times the usual events on one day",
            f,
            [Expected("volume_change", "anomaly", "events.csv", None, day)],
        )
    )

    f = copy()
    c = f["campaign_costs.csv"]
    c.loc[40, "spend_eur"] = ""
    f["campaign_costs.csv"] = pd.concat([c, c.iloc[[7]]], ignore_index=True)
    scenarios.append(
        Scenario(
            "S13",
            "Generic CSV with an empty cell and a repeated row",
            f,
            [
                Expected("empty_cell", "warning", "campaign_costs.csv", sheet_row(40)),
                Expected("duplicate_row", "critical", "campaign_costs.csv", sheet_row(len(c))),
            ],
        )
    )

    f = copy()
    renamed = f.pop("events.csv").drop(columns=["user_id"])
    f["events_export.csv"] = renamed
    scenarios.append(
        Scenario(
            "S14",
            "Events file without the user_id column (recognised by file name)",
            f,
            [Expected("missing_column", "critical", "events_export.csv", None)],
        )
    )

    f = copy()
    f["mapping.csv"].loc[12, "status"] = "deleted"
    scenarios.append(
        Scenario(
            "S15",
            "Unsupported mapping status",
            f,
            [Expected("unsupported_status", "critical", "mapping.csv", sheet_row(12))],
        )
    )
    return scenarios
