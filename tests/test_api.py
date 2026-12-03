"""FR1, FR9 to FR12 and security NFRs through the HTTP interface."""

from __future__ import annotations

import csv
import io
import sqlite3

from tests.conftest import EVENTS_HEADER


def upload(client, files):
    return client.post(
        "/api/scans", files=[("files", (name, data, "text/csv")) for name, data in files]
    )


def demo_files(demo_dir):
    return [(p.name, p.read_bytes()) for p in sorted(demo_dir.glob("*.csv"))]


def test_index_and_security_headers(client):
    r = client.get("/")
    assert r.status_code == 200 and "Data Quality Lab" in r.text
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_full_scan_cycle(client, demo_dir):
    r = upload(client, demo_files(demo_dir))
    assert r.status_code == 201
    scan = r.json()
    assert scan["file_count"] == 4 and scan["rows_analysed"] == 21650
    assert {f["dataset_type"] for f in scan["files"]} == {
        "events",
        "postbacks",
        "mapping",
        "generic",
    }
    events = next(f for f in scan["files"] if f["dataset_type"] == "events")
    assert len(events["daily_volume"]) == 28

    history = client.get("/api/scans").json()["scans"]
    assert history[0]["id"] == scan["id"]
    assert client.get(f"/api/scans/{scan['id']}").json()["quality_score"] == scan["quality_score"]


def test_findings_filters_and_pagination(client):
    rows = (
        "".join(f"E{i},click,,OBJ-1,2026-09-01T10:00:00Z,\n" for i in range(30))
        + "E1,click,U1,OBJ-1,bad,\n"
    )
    scan = upload(client, [("events.csv", (EVENTS_HEADER + rows).encode())]).json()
    page = client.get(f"/api/scans/{scan['id']}/findings", params={"limit": 10}).json()
    assert (
        page["total"] == 32 and len(page["items"]) == 10
    )  # 30 missing values, 1 duplicate id, 1 timestamp
    only = client.get(
        f"/api/scans/{scan['id']}/findings", params={"rule": "invalid_timestamp"}
    ).json()
    assert only["total"] == 1 and only["items"][0]["row_number"] == 32
    search = client.get(f"/api/scans/{scan['id']}/findings", params={"q": "bad"}).json()
    assert search["total"] == 1
    assert (
        client.get(f"/api/scans/{scan['id']}/findings", params={"severity": "fatal"}).status_code
        == 422
    )


def test_csv_export_neutralises_formulas(client):
    text = 'name,amount\n=HYPERLINK("http://x"),-5\n=HYPERLINK("http://x"),-5\n'
    scan = upload(client, [("generic.csv", text.encode())]).json()
    r = client.get(f"/api/scans/{scan['id']}/findings.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert len(rows) == 1 and rows[0]["rule"] == "duplicate_row"
    assert "attachment" in r.headers["content-disposition"]


def test_pdf_report(client, demo_dir):
    scan = upload(client, demo_files(demo_dir)).json()
    r = client.get(f"/api/scans/{scan['id']}/report.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")


def test_unknown_scan_returns_404(client):
    assert client.get("/api/scans/9999").status_code == 404
    assert client.get("/api/scans/9999/report.pdf").status_code == 404


def test_limits_are_enforced_by_the_api(client):
    assert upload(client, [(f"f{i}.csv", b"a\n1\n") for i in range(6)]).status_code == 400
    assert upload(client, [("big.csv", b"a\n" + b"1\n" * (3 * 1024 * 1024 + 1))]).status_code == 413
    assert upload(client, [("notes.txt", b"a\n1\n")]).status_code == 415
    r = upload(client, [("bad.csv", "a\n\xe9\n".encode("latin-1"))])
    assert r.status_code == 422 and "UTF-8" in r.json()["detail"]


def test_raw_rows_are_not_persisted(client, tmp_path):
    text = (
        EVENTS_HEADER
        + "E1,click,U-SECRET-1,OBJ-1,2026-09-01T10:00:00Z,\nE2,click,,OBJ-1,2026-09-01T10:00:00Z,\n"
    )
    upload(client, [("events.csv", text.encode())])
    con = sqlite3.connect(tmp_path / "test.sqlite3")
    dump = "\n".join(con.iterdump())
    assert "U-SECRET-1" not in dump  # a valid value from a clean row is not stored
    messages = [m for (m,) in con.execute("SELECT message FROM finding")]
    assert messages == ["Required field 'user_id' is empty."]


def test_path_in_file_name_is_removed(client):
    scan = upload(
        client, [("../../events.csv", (EVENTS_HEADER + "E1,click,U1,O,2026-09-01,\n").encode())]
    ).json()
    assert scan["files"][0]["file_name"] == "events.csv"


def test_api_documentation_is_served_locally(client):
    page = client.get("/docs")
    assert page.status_code == 200 and "/static/swagger/swagger-ui-bundle.js" in page.text
    assert "cdn." not in page.text
    assert client.get("/static/swagger/swagger-ui-bundle.js").status_code == 200
    assert client.get("/openapi.json").json()["info"]["title"] == "Data Quality Lab"
