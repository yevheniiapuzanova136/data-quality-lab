"""Statistical anomaly detection.

Two checks are implemented: numeric outliers based on the outer interquartile-range
fences and changes in daily record volume against a rolling seven-day median.
Anomaly flags never change the quality score; they point to behaviour that the
analyst should review.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import config
from .config import ANOMALY
from .models import FileResult, Finding
from .rules import parse_numbers, parse_timestamps, record, sheet_row, short


@dataclass
class OutlierModel:
    method: str  # "iqr" or "mean_ad" (fallback when IQR = 0) or "none"
    n: int
    q1: float | None = None
    median: float | None = None
    q3: float | None = None
    lower: float | None = None
    upper: float | None = None
    scale: float | None = None


def fit_outlier_model(values: np.ndarray) -> OutlierModel:
    """Fit the outer-fence model; fall back to a modified z-score when IQR is zero."""
    values = np.asarray(values, dtype=float)
    n = int(values.size)
    if n < config.OUTLIER_MIN_VALUES:
        return OutlierModel(method="none", n=n)
    q1, median, q3 = (float(v) for v in np.percentile(values, [25, 50, 75]))
    iqr = q3 - q1
    if iqr > 0:
        k = config.OUTLIER_IQR_MULTIPLIER
        return OutlierModel("iqr", n, q1, median, q3, q1 - k * iqr, q3 + k * iqr)
    mean_ad = float(np.mean(np.abs(values - median)))
    if mean_ad == 0:
        return OutlierModel(method="none", n=n, q1=q1, median=median, q3=q3)
    scale = config.MEAN_AD_SCALE * mean_ad
    limit = config.OUTLIER_FALLBACK_THRESHOLD * scale
    return OutlierModel("mean_ad", n, q1, median, q3, median - limit, median + limit, scale)


def detect_numeric_outliers(result: FileResult) -> OutlierModel | None:
    schema = config.SCHEMAS.get(result.parsed.dataset_type)
    if (
        not schema
        or not schema.numeric_column
        or schema.numeric_column not in result.parsed.frame.columns
    ):
        return None
    column = schema.numeric_column
    numbers = parse_numbers(result.parsed.frame[column]).dropna()
    model = fit_outlier_model(numbers.to_numpy())
    if model.method == "none":
        return model
    flagged = numbers[(numbers < model.lower) | (numbers > model.upper)]
    for idx, value in flagged.items():
        side = "below the lower" if value < model.lower else "above the upper"
        bound = model.lower if value < model.lower else model.upper
        if model.method == "iqr":
            basis = (
                f"{side} outer fence {bound:.2f} (Q1 = {model.q1:.2f}, Q3 = {model.q3:.2f}, k = 3)"
            )
        else:
            basis = f"{side} limit {bound:.2f} of the modified z-score fallback (IQR = 0, median = {model.median:.2f})"
        record(
            result,
            Finding(
                severity=ANOMALY,
                rule="numeric_outlier",
                dataset=result.parsed.dataset_type,
                file_name=result.parsed.file_name,
                row_number=sheet_row(idx),
                column=column,
                value=short(result.parsed.frame[column].iat[idx]),
                message=f"Value {value:.2f} is {basis}.",
            ),
            None,
        )
    return model


def daily_volume_series(timestamps: pd.Series) -> pd.DataFrame:
    """Daily counts per UTC day with the rolling median of the preceding days."""
    valid = timestamps.dropna()
    if valid.empty:
        return pd.DataFrame(columns=["day", "count", "baseline", "ratio", "flagged"])
    days = valid.dt.floor("D")
    counts = days.value_counts().sort_index()
    full_range = pd.date_range(counts.index.min(), counts.index.max(), freq="D", tz="UTC")
    counts = counts.reindex(full_range, fill_value=0)
    window = config.VOLUME_WINDOW_DAYS
    baseline = counts.shift(1).rolling(window=window, min_periods=window).median()
    frame = pd.DataFrame(
        {"day": counts.index, "count": counts.to_numpy(), "baseline": baseline.to_numpy()}
    )
    eligible = frame["baseline"] >= config.VOLUME_MIN_BASELINE
    frame["ratio"] = np.where(
        eligible, frame["count"] / frame["baseline"].where(eligible, 1), np.nan
    )
    frame["flagged"] = eligible & (
        (frame["ratio"] < config.VOLUME_LOW_RATIO) | (frame["ratio"] > config.VOLUME_HIGH_RATIO)
    )
    return frame


def detect_volume_changes(result: FileResult) -> None:
    schema = config.SCHEMAS.get(result.parsed.dataset_type)
    if (
        not schema
        or not schema.timestamp_column
        or schema.timestamp_column not in result.parsed.frame.columns
    ):
        return
    series = daily_volume_series(parse_timestamps(result.parsed.frame[schema.timestamp_column]))
    points = []
    for row in series.itertuples(index=False):
        day = row.day.strftime("%Y-%m-%d")
        baseline = None if pd.isna(row.baseline) else float(row.baseline)
        ratio = None if pd.isna(row.ratio) else float(row.ratio)
        points.append(
            {
                "day": day,
                "count": int(row.count),
                "baseline": baseline,
                "ratio": ratio,
                "flagged": bool(row.flagged),
            }
        )
        if row.flagged:
            direction = "below 50 %" if ratio < config.VOLUME_LOW_RATIO else "above 200 %"
            record(
                result,
                Finding(
                    severity=ANOMALY,
                    rule="volume_change",
                    dataset=result.parsed.dataset_type,
                    file_name=result.parsed.file_name,
                    column=schema.timestamp_column,
                    value=day,
                    message=(
                        f"{int(row.count)} records on {day} (UTC) against a median of {baseline:g} "
                        f"for the preceding {config.VOLUME_WINDOW_DAYS} days ({ratio * 100:.0f} %, {direction})."
                    ),
                ),
                None,
            )
    result.daily_volume = points
