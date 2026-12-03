"""Tests of direct event ingestion: validation module and POST/GET/DELETE /api/events."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import pytest

from app.stream import PayloadError, validate_events

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)


def event(**overrides):
    base = {"event_id": "EVT-1", "event_type": "page_view", "user_id": "U-1", "timestamp": "2026-11-26T10:00:00Z"}
    base.update(overrides)
    return {k: v for k, v in base.items() if v is not ...}


def rules_of(result, index=0):
    return [(f.severity, f.rule, f.field) for f in result.results[index].sorted_findings()]


# --------------------------------------------------------------------------- validation module


def test_valid_event_is_accepted_without_findings():
    batch = validate_events(event(object_id="OBJ-1", value=49.9), now=NOW)
    assert batch.results[0].status == "accepted" and batch.quality_score == 100.0
    assert batch.results[0].event_time == "2026-11-26T10:00:00Z"


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"user_id": ""}, ("critical", "missing_value", "user_id")),
        ({"timestamp": ...}, ("critical", "missing_value", "timestamp")),
        ({"timestamp": "2026-09-31T10:00:00Z"}, ("critical", "invalid_timestamp", "timestamp")),
        ({"value": "24,50"}, ("critical", "invalid_number", "value")),
        ({"value": True}, ("critical", "invalid_number", "value")),
        ({"event_type": 5}, ("critical", "invalid_type", "event_type")),
    ],
)
def test_critical_defects_reject_the_event(overrides, expected):
    batch = validate_events(event(**overrides), now=NOW)
    assert batch.results[0].status == "rejected"
    assert expected in rules_of(batch)


def test_warnings_keep_the_event_accepted():
    batch = validate_events(
        event(user_id=" U-1", timestamp="2026-11-26T13:00:00Z", campaign="autumn"), now=NOW
    )
    assert batch.results[0].status == "accepted_with_warnings"
    assert {r for _s, r, _f in rules_of(batch)} == {"untrimmed_identifier", "future_timestamp", "unexpected_field"}
    assert batch.quality_score == 100.0


def test_timestamp_offsets_are_converted_to_utc():
    batch = validate_events(event(timestamp="2026-11-26T12:00:00+02:00"), now=NOW)
    assert batch.results[0].event_time == "2026-11-26T10:00:00Z"


def test_duplicates_within_the_request_and_with_earlier_events():
    batch = validate_events([event(), event(), event(event_id="EVT-9")], known_ids={"EVT-9"}, now=NOW)
    assert [r.status for r in batch.results] == ["accepted", "rejected", "rejected"]
    assert "(event 1)" in batch.results[1].findings[0].message
    assert "earlier" in batch.results[2].findings[0].message
    assert batch.dimensions["uniqueness"].percent() == 33.33


def test_quality_score_is_truncated_share_of_accepted_events():
    batch = validate_events([event(event_id="A"), event(event_id="B"), event(event_id="C", user_id="")], now=NOW)
    assert batch.quality_score == 66.66


def test_outlier_uses_the_same_model_as_the_csv_detector():
    history = [40, 42, 45, 47, 50, 52, 55, 58, 60, 61]
    batch = validate_events([event(value=51.0), event(event_id="EVT-2", value=9800)], history_values=history, now=NOW)
    assert batch.results[0].status == "accepted"
    assert batch.results[1].status == "accepted_with_warnings"
    assert batch.results[1].findings[0].rule == "numeric_outlier"
    assert "outer fence" in batch.results[1].findings[0].message


def test_no_outlier_test_without_enough_values():
    batch = validate_events(event(value=9800), history_values=[10, 20], now=NOW)
    assert batch.results[0].findings == []


def test_payload_shape_errors():
    with pytest.raises(PayloadError):
        validate_events([])
    with pytest.raises(PayloadError):
        validate_events("text")
    with pytest.raises(PayloadError) as exc:
        validate_events([event()] * 501)
    assert exc.value.status_code == 413
    batch = validate_events([event(), "not an object"], now=NOW)
    assert batch.results[1].findings[0].rule == "invalid_event"


# --------------------------------------------------------------------------- HTTP API


def test_post_events_validates_and_stores_results(client):
    response = client.post("/api/events", json=[event(), event(event_id="EVT-2", user_id="")])
    assert response.status_code == 200
    body = response.json()
    assert (body["received"], body["accepted"], body["rejected"], body["quality_score"]) == (2, 1, 1, 50.0)
    summary = client.get("/api/events").json()
    assert summary["received"] == 2 and summary["requests"] == 1
    assert summary["findings_by_rule"] == {"missing_value": 1}


def test_duplicate_across_requests_but_rejected_ids_can_be_resent(client):
    client.post("/api/events", json=[event(), event(event_id="EVT-2", timestamp="bad")])
    second = client.post("/api/events", json=[event(), event(event_id="EVT-2")]).json()
    assert [r["status"] for r in second["results"]] == ["rejected", "accepted"]


def test_post_events_rejects_malformed_bodies(client):
    assert client.post("/api/events", content=b"{not json", headers={"Content-Type": "application/json"}).status_code == 400
    assert client.post("/api/events", json=[]).status_code == 400
    assert client.post("/api/events", json=[event()] * 501).status_code == 413
    big = b'{"event_id":"' + b"x" * (1024 * 1024) + b'"}'
    assert client.post("/api/events", content=big, headers={"Content-Type": "application/json"}).status_code == 413


def test_event_payload_is_not_stored_whole(client, tmp_path):
    client.post("/api/events", json=event(user_id="SECRET-USER-42", object_id="OBJ-1"))
    dump = "\n".join(sqlite3.connect(tmp_path / "test.sqlite3").iterdump())
    assert "SECRET-USER-42" not in dump and "EVT-1" in dump


def test_delete_clears_history_and_csv_scans_are_unaffected(client):
    client.post("/api/events", json=event())
    assert client.delete("/api/events").json() == {"deleted": 1}
    assert client.get("/api/events").json()["received"] == 0
    upload = client.post(
        "/api/scans",
        files=[("files", ("events.csv", b"event_id,event_type,user_id,timestamp\nE1,pv,U1,2026-09-01T10:00:00Z\n", "text/csv"))],
    )
    assert upload.status_code == 201 and upload.json()["quality_score"] == 100.0


def test_demo_page_and_api_documentation(client):
    page = client.get("/demo")
    assert page.status_code == 200 and "/static/demo.js" in page.text
    schema = client.get("/openapi.json").json()
    assert set(schema["paths"]["/api/events"]) == {"post", "get", "delete"}
    assert "AnalyticsEvent" in schema["components"]["schemas"]
