"""FR6, FR7, FR8: statistical anomaly detection, quality score and dimensions."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from app.anomalies import daily_volume_series, fit_outlier_model
from app.engine import analyse
from tests.conftest import EVENTS_HEADER, POSTBACKS_HEADER, csv_upload


def test_outer_fences_follow_the_definition():
    values = np.array([10, 11, 12, 13, 14, 15, 16, 17, 18, 19], dtype=float)
    model = fit_outlier_model(values)
    q1, q3 = np.percentile(values, [25, 75])
    assert model.method == "iqr"
    assert model.lower == pytest.approx(q1 - 3 * (q3 - q1))
    assert model.upper == pytest.approx(q3 + 3 * (q3 - q1))


def test_fewer_than_eight_values_are_not_tested():
    assert fit_outlier_model(np.array([1, 2, 3, 4, 5, 6, 1000.0])).method == "none"


def test_fallback_when_iqr_is_zero():
    values = np.array([5.0] * 12 + [5.5, 400.0])
    model = fit_outlier_model(values)
    assert model.method == "mean_ad"
    assert model.lower < 5.5 < model.upper and 400.0 > model.upper


def test_constant_values_produce_no_model():
    assert fit_outlier_model(np.array([7.0] * 20)).method == "none"


def _postbacks(amounts):
    rows = "".join(f"P{i},C{i},approved,2026-09-01T10:00:00Z,{a}\n" for i, a in enumerate(amounts))
    return csv_upload("postbacks.csv", POSTBACKS_HEADER + rows)


def test_outliers_are_anomalies_and_do_not_change_score():
    result = analyse([_postbacks([20, 21, 22, 23, 24, 25, 26, 27, 28, 500])])
    flags = [f for f in result.files[0].findings if f.rule == "numeric_outlier"]
    assert [f.row_number for f in flags] == [11]
    assert flags[0].severity == "anomaly" and result.quality_score == 100.0


def _series(counts):
    start = datetime(2026, 9, 1, tzinfo=timezone.utc)
    stamps = [start + timedelta(days=d, hours=1) for d, n in enumerate(counts) for _ in range(n)]
    return pd.Series(pd.to_datetime(stamps, utc=True))


def test_volume_baseline_uses_preceding_seven_days_only():
    frame = daily_volume_series(_series([10] * 7 + [4, 10, 25]))
    assert frame["baseline"].iloc[:7].isna().all()
    assert frame.loc[7, "baseline"] == 10 and bool(frame.loc[7, "flagged"])  # 40 % of baseline
    assert frame.loc[8, "baseline"] == 10 and not bool(frame.loc[8, "flagged"])
    assert bool(frame.loc[9, "flagged"])  # 250 % of baseline


def test_thresholds_are_strict_inequalities():
    frame = daily_volume_series(_series([10] * 7 + [5, 20]))
    assert not frame["flagged"].any()  # exactly 50 % and exactly 200 % are not flagged


def test_low_baseline_is_not_flagged():
    frame = daily_volume_series(_series([2] * 7 + [9]))
    assert not frame["flagged"].any()


def test_missing_days_count_as_zero():
    stamps = _series([10] * 7)
    gap = pd.Series(pd.to_datetime([datetime(2026, 9, 10, 5, tzinfo=timezone.utc)] * 10, utc=True))
    frame = daily_volume_series(pd.concat([stamps, gap], ignore_index=True))
    assert list(frame["count"]) == [10] * 7 + [0, 0, 10]
    assert bool(frame.loc[7, "flagged"])


def test_row_with_several_critical_findings_counts_once():
    text = (
        EVENTS_HEADER + "E1,click,,OBJ-1,not-a-date,abc\nE2,click,U2,OBJ-1,2026-09-01T10:00:00Z,\n"
    )
    result = analyse([csv_upload("events.csv", text)])
    assert result.counts["critical"] == 3
    assert result.rows_with_critical == 1 and result.quality_score == 50.0


def test_score_is_truncated_not_rounded():
    rows = "".join(f"E{i},click,U1,OBJ-1,2026-09-01T10:00:00Z,\n" for i in range(19999))
    rows += "E-bad,click,,OBJ-1,2026-09-01T10:00:00Z,\n"
    result = analyse([csv_upload("events.csv", EVENTS_HEADER + rows)])
    assert result.quality_score == 99.99  # 99.995 would round to 100.00


def test_dimensions_are_reported(demo_dir):
    from app.ingest import RawUpload

    uploads = [RawUpload(p.name, p.read_bytes()) for p in sorted(demo_dir.glob("*.csv"))]
    result = analyse(uploads)
    assert result.dimensions == {
        "completeness": 100.0,
        "uniqueness": 100.0,
        "validity": 100.0,
        "consistency": 100.0,
    }
    assert result.counts["critical"] == 0 and result.counts["warning"] == 0
