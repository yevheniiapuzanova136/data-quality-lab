"""Generate the demonstration CSV files of Data Quality Lab.

The files contain synthetic records only (no personal or production data). A fixed
random seed makes every run produce exactly the same files, so that test results
can be repeated and compared.

Usage: python scripts/generate_demo_data.py [output_dir] [--days 28] [--scale 1.0]
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

SEED = 20260917
START = datetime(2026, 9, 1, tzinfo=timezone.utc)


def make_mapping(rng: np.random.Generator, n: int = 40) -> pd.DataFrame:
    kinds = ["Product page", "Landing page", "Offer", "Article", "Category page"]
    projects = ["Autumn sale", "Brand awareness", "Retargeting", "Newsletter"]
    statuses = ["active"] * (n - 6) + ["paused"] * 4 + ["archived"] * 2
    rng.shuffle(statuses)
    externals = rng.choice(np.arange(10000, 99999), size=n, replace=False)
    return pd.DataFrame(
        {
            "internal_id": [f"OBJ-{i:03d}" for i in range(1, n + 1)],
            "external_id": [f"EXT-{e}" for e in externals],
            "object_name": [f"{kinds[i % len(kinds)]} {i:02d}" for i in range(1, n + 1)],
            "project": [projects[int(rng.integers(0, len(projects)))] for _ in range(n)],
            "status": statuses,
        }
    )


def _timestamps(rng: np.random.Generator, day: datetime, n: int) -> list[str]:
    seconds = np.sort(rng.integers(0, 86400, size=n))
    return [(day + timedelta(seconds=int(s))).strftime("%Y-%m-%dT%H:%M:%SZ") for s in seconds]


def daily_counts(rng: np.random.Generator, days: int, base: float) -> list[int]:
    counts = []
    for d in range(days):
        weekday = (START + timedelta(days=d)).weekday()
        factor = 0.8 if weekday >= 5 else 1.0  # weekends are quieter
        counts.append(int(rng.poisson(base * factor)))
    return counts


def make_events(
    rng: np.random.Generator, mapping: pd.DataFrame, days: int, base: float
) -> pd.DataFrame:
    active = mapping.loc[mapping["status"] == "active", "internal_id"].to_numpy()
    types = np.array(["page_view", "click", "sign_up", "purchase"])
    probs = np.array([0.70, 0.20, 0.06, 0.04])
    users = np.array([f"U-{u:05d}" for u in range(1, 2501)])
    frames = []
    for d, n in enumerate(daily_counts(rng, days, base)):
        day = START + timedelta(days=d)
        event_type = rng.choice(types, size=n, p=probs)
        object_id = rng.choice(active, size=n)
        object_id = np.where(
            event_type == "sign_up", "", object_id
        )  # sign-ups are not tied to an object
        value = np.where(
            event_type == "purchase", np.round(rng.gamma(9.0, 6.0, size=n), 2).astype(str), ""
        )
        frames.append(
            pd.DataFrame(
                {
                    "event_type": event_type,
                    "user_id": rng.choice(users, size=n),
                    "object_id": object_id,
                    "timestamp": _timestamps(rng, day, n),
                    "value": value,
                }
            )
        )
    events = pd.concat(frames, ignore_index=True)
    events.insert(0, "event_id", [f"EV-{i:07d}" for i in range(1, len(events) + 1)])
    return events


def make_postbacks(rng: np.random.Generator, days: int, base: float) -> pd.DataFrame:
    frames = []
    for d, n in enumerate(daily_counts(rng, days, base)):
        day = START + timedelta(days=d)
        status = rng.choice(["approved", "pending", "rejected"], size=n, p=[0.7, 0.2, 0.1])
        amount = np.round(rng.gamma(6.0, 4.0, size=n), 2).astype(str)
        amount = np.where(status == "rejected", "", amount)
        frames.append(
            pd.DataFrame(
                {
                    "click_id": [f"CLK-{x:010x}" for x in rng.integers(0, 16**10, size=n)],
                    "status": status,
                    "timestamp": _timestamps(rng, day, n),
                    "amount": amount,
                }
            )
        )
    postbacks = pd.concat(frames, ignore_index=True)
    postbacks.insert(0, "postback_id", [f"PB-{i:06d}" for i in range(1, len(postbacks) + 1)])
    return postbacks


def make_campaign_costs(rng: np.random.Generator, days: int) -> pd.DataFrame:
    rows = []
    for d in range(days):
        date = (START + timedelta(days=d)).strftime("%Y-%m-%d")
        for channel in ("search", "social", "display", "email"):
            clicks = int(
                rng.poisson({"search": 900, "social": 600, "display": 350, "email": 150}[channel])
            )
            rows.append(
                {
                    "date": date,
                    "channel": channel,
                    "clicks": clicks,
                    "spend_eur": round(clicks * float(rng.uniform(0.15, 0.6)), 2),
                }
            )
    return pd.DataFrame(rows)


def generate(
    out_dir: Path, days: int = 28, scale: float = 1.0, seed: int = SEED
) -> dict[str, Path]:
    rng = np.random.default_rng(seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    mapping = make_mapping(rng)
    tables = {
        "mapping.csv": mapping,
        "events.csv": make_events(rng, mapping, days, 700 * scale),
        "postbacks.csv": make_postbacks(rng, days, 120 * scale),
        "campaign_costs.csv": make_campaign_costs(rng, days),
    }
    paths = {}
    for name, frame in tables.items():
        path = out_dir / name
        frame.to_csv(path, index=False, lineterminator="\n")
        paths[name] = path
    return paths


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out_dir", nargs="?", default="demo_data")
    parser.add_argument("--days", type=int, default=28)
    parser.add_argument("--scale", type=float, default=1.0)
    args = parser.parse_args()
    for name, path in generate(Path(args.out_dir), args.days, args.scale).items():
        rows = sum(1 for _ in open(path, encoding="utf-8")) - 1
        print(f"{name:20s} {rows:6d} rows  {path.stat().st_size:9d} bytes")
