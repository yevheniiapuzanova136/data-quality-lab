"""Performance measurement through the real HTTP interface.

A local Uvicorn server is started, the typical demonstration scan and a scan at the
upper limits of the prototype (five files, 40,000 data rows each) are submitted five
times, and the response times and the peak resident memory of the server are recorded.

Usage (from the project root): python -m evaluation.performance
"""

from __future__ import annotations

import json
import os
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

import httpx
import numpy as np
import pandas as pd

from scripts.generate_demo_data import generate

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "evaluation" / "results"
PORT = 8765
RUNS = 5


def build_max_set(out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    big = generate(out / "src", days=60, scale=1.0)  # about 39,000 events per 56 days
    events = pd.read_csv(big["events.csv"], dtype=str, keep_default_na=False)
    while len(events) < 40_000:
        events = pd.concat([events, events], ignore_index=True)
    events = events.iloc[:40_000].copy()
    events["event_id"] = [f"EV-{i:07d}" for i in range(1, 40_001)]
    postbacks = pd.read_csv(big["postbacks.csv"], dtype=str, keep_default_na=False)
    postbacks = (
        pd.concat([postbacks] * (40_000 // len(postbacks) + 1), ignore_index=True)
        .iloc[:40_000]
        .copy()
    )
    postbacks["postback_id"] = [f"PB-{i:06d}" for i in range(1, 40_001)]
    mapping = pd.read_csv(big["mapping.csv"], dtype=str, keep_default_na=False)
    extra = pd.DataFrame(
        {
            "internal_id": [f"OBJ-X{i:05d}" for i in range(40_000 - len(mapping))],
            "external_id": [f"EXT-X{i:05d}" for i in range(40_000 - len(mapping))],
            "object_name": "Archive item",
            "project": "Archive",
            "status": "archived",
        }
    )
    mapping = pd.concat([mapping, extra], ignore_index=True)
    rng = np.random.default_rng(7)
    generic = pd.DataFrame(
        rng.integers(0, 10_000, size=(40_000, 25)), columns=[f"metric_{i:02d}" for i in range(25)]
    )
    events2 = events.copy()
    events2["event_id"] = [f"EW-{i:07d}" for i in range(1, 40_001)]
    files = {
        "events_a.csv": events,
        "events_b.csv": events2,
        "postbacks.csv": postbacks,
        "mapping.csv": mapping,
        "metrics_wide.csv": generic,
    }
    paths = []
    for name, frame in files.items():
        p = out / name
        frame.to_csv(p, index=False, lineterminator="\n")
        paths.append(p)
    return paths


def peak_rss_kib(pid: int) -> int:
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith("VmHWM:"):
            return int(line.split()[1])
    return -1


def measure(client: httpx.Client, paths: list[Path]) -> dict:
    payload = [("files", (p.name, p.read_bytes(), "text/csv")) for p in paths]
    totals, engine, pdf, csv_ = [], [], [], []
    for _ in range(RUNS):
        t0 = time.perf_counter()
        r = client.post(f"http://127.0.0.1:{PORT}/api/scans", files=payload)
        totals.append((time.perf_counter() - t0) * 1000)
        r.raise_for_status()
        scan = r.json()
        engine.append(scan["duration_ms"])
        t0 = time.perf_counter()
        client.get(f"http://127.0.0.1:{PORT}/api/scans/{scan['id']}/report.pdf").raise_for_status()
        pdf.append((time.perf_counter() - t0) * 1000)
        t0 = time.perf_counter()
        client.get(
            f"http://127.0.0.1:{PORT}/api/scans/{scan['id']}/findings.csv"
        ).raise_for_status()
        csv_.append((time.perf_counter() - t0) * 1000)
    return {
        "files": [p.name for p in paths],
        "bytes": sum(p.stat().st_size for p in paths),
        "rows": scan["rows_analysed"],
        "quality_score": scan["quality_score"],
        "counts": {
            "critical": scan["critical_count"],
            "warning": scan["warning_count"],
            "anomaly": scan["anomaly_count"],
        },
        "upload_and_scan_ms": {
            "median": round(statistics.median(totals)),
            "min": round(min(totals)),
            "max": round(max(totals)),
        },
        "engine_ms": {
            "median": round(statistics.median(engine)),
            "min": min(engine),
            "max": max(engine),
        },
        "pdf_ms_median": round(statistics.median(pdf)),
        "csv_ms_median": round(statistics.median(csv_)),
    }


def main() -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    work = ROOT / "evaluation" / "perf_data"
    demo = generate(work / "demo")
    max_set = build_max_set(work / "max")
    env = dict(os.environ, DQL_DB_PATH=str(work / "perf.sqlite3"))
    if (work / "perf.sqlite3").exists():
        (work / "perf.sqlite3").unlink()
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(PORT),
            "--log-level",
            "warning",
        ],
        cwd=ROOT,
        env=env,
    )
    try:
        with httpx.Client(timeout=120) as client:
            for _ in range(50):
                try:
                    client.get(f"http://127.0.0.1:{PORT}/api/health")
                    break
                except httpx.HTTPError:
                    time.sleep(0.2)
            typical = measure(client, sorted(demo.values()))
            maximum = measure(client, max_set)
        peak = peak_rss_kib(server.pid)
    finally:
        server.terminate()
        server.wait(10)
    cpu = next(
        (
            l.split(":", 1)[1].strip()
            for l in Path("/proc/cpuinfo").read_text().splitlines()
            if l.startswith("model name")
        ),
        platform.processor(),
    )
    out = {
        "environment": {
            "cpu": cpu,
            "logical_cpus": os.cpu_count(),
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "runs": RUNS,
        },
        "typical": typical,
        "maximum": maximum,
        "server_peak_rss_mib": round(peak / 1024, 1),
    }
    (RESULTS / "performance.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
