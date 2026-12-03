# Data Quality Lab

Locally run web application for data quality assessment and anomaly detection in CSV
exports (events, postbacks, identifier mappings and generic tables). Bachelor thesis
project, Vilnius University Šiauliai Academy, study programme Programų sistemos.

## Requirements

Python 3.11 or newer. Install the dependencies in a virtual environment:

    python -m venv .venv
    source .venv/bin/activate          # Windows: .venv\Scripts\activate
    pip install -r requirements.txt

## Run

    python scripts/generate_demo_data.py demo_data   # optional: synthetic demonstration files
    uvicorn app.main:app --host 127.0.0.1 --port 8000

Open http://127.0.0.1:8000 in a browser, select up to five CSV files and press
"Run checks". Interactive API documentation (Swagger UI, bundled locally, works offline)
is available at http://127.0.0.1:8000/docs. Scan metadata and findings are stored in data/dql.sqlite3 (the path can
be changed with the environment variable DQL_DB_PATH). Raw uploaded rows are not stored.

## Direct event ingestion (since v1.2)

Besides CSV uploads, a website or another application can send individual web analytics
events as JSON, without a CSV file:

```
curl -X POST http://127.0.0.1:8000/api/events -H "Content-Type: application/json" \
     -d '{"event_id":"EVT-1","event_type":"purchase","user_id":"U-1","timestamp":"2026-11-26T10:00:00Z","value":49.9}'
```

- `POST /api/events` accepts one event object or an array of up to 500 events (body up to 1 MiB).
  Every event is checked with the events rules (required fields, field types, ISO 8601 timestamp,
  numeric value, identifiers with spaces, duplicate `event_id` within the request and with earlier
  events, unexpected fields, timestamps more than 5 minutes in the future) and its `value` is
  compared with earlier accepted values by the same outlier model as in CSV scans. The response
  gives the status of every event (`accepted`, `accepted_with_warnings`, `rejected`), its findings,
  the quality score of the request and the completeness, uniqueness and validity dimensions.
- `GET /api/events` returns totals, findings by rule and the most recent results;
  `DELETE /api/events` clears the history.
- Only the event identifier, type, time, value and validation result are stored (no user identifiers);
  the 10,000 most recent events are kept.
- The demonstration page http://127.0.0.1:8000/demo simulates a website that sends valid and
  invalid events and shows how they are validated.
- To let another website send events from the browser, list its origin in the environment
  variable `DQL_EVENT_ORIGINS` (comma-separated), for example
  `DQL_EVENT_ORIGINS=http://localhost:5500`.

The CSV upload and analysis work exactly as before.

## Tests and evaluation

    python -m pytest -q                      # unit and API tests
    python -m evaluation.run_evaluation      # controlled defect scenarios S00 to S15
    python -m evaluation.performance         # response time at typical and maximum load

Results are written to evaluation/results/.

## Limits of the prototype

One local user; UTF-8 CSV files; at most 5 files, 6 MiB per file, 20 MiB per scan,
40,000 data rows and 80 columns per file. No live connectors, user accounts or
automatic data correction. The daily-volume check uses a seven-day rolling median and
does not adjust for weekday effects, holidays or seasonality.

## Project structure

    app/config.py       limits, dataset schemas, thresholds
    app/ingest.py       upload validation and CSV parsing
    app/inference.py    dataset type inference (columns, file-name fallback)
    app/rules.py        validation rules (Strategy pattern)
    app/anomalies.py    outer-fence outliers and daily-volume changes
    app/engine.py       scan orchestration, quality score and dimensions (Facade)
    app/storage.py      SQLite repository
    app/reporting.py    CSV export and PDF report (ReportLab)
    app/main.py         FastAPI routes
    app/static/         browser interface (HTML, CSS, JavaScript without external libraries)
    scripts/            demonstration data generator (fixed seed)
    evaluation/         scenario evaluation and performance measurement
    tests/              pytest test suite
