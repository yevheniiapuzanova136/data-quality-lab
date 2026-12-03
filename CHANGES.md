# Changes in version 1.2 (26 November 2026)

New ingestion scenario recommended by the supervisor: individual web analytics events sent as JSON.

1. `POST /api/events` receives one event or an array of up to 500 events and validates each one
   (new module app/stream.py). Rules reused from the events schema: missing_value, invalid_timestamp,
   invalid_number, untrimmed_identifier, duplicate_id (within the request and against earlier
   accepted events); rules specific to the JSON scenario: invalid_event, invalid_type,
   unexpected_field, future_timestamp. The numeric_outlier model of the CSV detector is applied to
   the values of earlier accepted events together with the request. The response contains the
   status and findings of every event, the quality score and the dimensions of the request.
2. `GET /api/events` (totals and recent results) and `DELETE /api/events` (reset).
3. New SQLite table event_log (class EventRepository in app/storage.py): event identifier, type,
   time, value, status and findings; the full event body and user identifiers are not stored;
   the 10,000 most recent events are kept.
4. Demonstration page /demo (app/static/demo.html, demo.js) that simulates a website sending valid,
   invalid and mixed batches, an extreme value and a repeated batch, and shows the results.
5. API documentation: events endpoints with a request schema (AnalyticsEvent) and examples; the
   endpoints are grouped as "CSV scans", "events (JSON)" and "service". Navigation links between
   the CSV page, the demo page and the documentation.
6. Optional CORS for other websites through the environment variable DQL_EVENT_ORIGINS.
7. Tests: 20 new test cases in tests/test_events_api.py; 81 tests pass.

The CSV upload, analysis, storage and export are unchanged.

# Changes (23 November 2026)

1. API documentation at /docs works. FastAPI loaded Swagger UI from a CDN, which the
   Content-Security-Policy blocked, so the page was blank. Swagger UI 5.35.1 is now bundled
   in app/static/swagger and started from a separate script file, so /docs works offline
   and the CSP is unchanged. ReDoc (/redoc) is disabled. Files: app/main.py, app/static/swagger/.
2. Daily volume chart for a single day. A one-point line is invisible, so a file whose
   records fall on one UTC day showed an empty chart. The day is now drawn as a marker with
   its record count, in the browser and in the PDF report. Files: app/static/app.js,
   app/static/styles.css, app/reporting.py.
3. Value column wrapping. Values were broken in the middle of a word ("chargebac k").
   They now wrap only between words. Files: app/static/app.js, app/static/styles.css.
4. Status letter case. Statuses are still compared case-insensitively and without
   surrounding spaces, but values such as "Approved" or " pending" are now reported by the
   new warning rule non_canonical_status (does not affect the quality score). File: app/rules.py.

Tests: two new tests (tests/test_rules.py, tests/test_api.py); 61 tests pass.
Evaluation scenarios S00-S15: unchanged, no missed or additional findings.
