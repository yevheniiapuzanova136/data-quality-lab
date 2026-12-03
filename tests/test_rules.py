"""FR3, FR4, FR5: rule-based validation of single files and across files."""

from __future__ import annotations

from app.engine import analyse
from tests.conftest import EVENTS_HEADER, MAPPING_HEADER, POSTBACKS_HEADER, csv_upload


def findings_of(result, rule=None):
    out = [f for fr in result.files for f in fr.findings]
    return [f for f in out if rule is None or f.rule == rule]


def test_clean_events_produce_no_findings():
    text = (
        EVENTS_HEADER
        + "E1,click,U1,OBJ-001,2026-09-01T10:00:00Z,\nE2,purchase,U2,OBJ-001,2026-09-01T11:00:00+02:00,19.90\n"
    )
    result = analyse([csv_upload("events.csv", text)])
    assert findings_of(result) == [] and result.quality_score == 100.0


def test_missing_required_value_is_critical_with_location():
    text = EVENTS_HEADER + "E1,click,,OBJ-001,2026-09-01T10:00:00Z,\n"
    [f] = findings_of(analyse([csv_upload("events.csv", text)]), "missing_value")
    assert (f.severity, f.row_number, f.column) == ("critical", 2, "user_id")


def test_whitespace_only_value_counts_as_missing():
    text = EVENTS_HEADER + "E1,click,   ,OBJ-001,2026-09-01T10:00:00Z,\n"
    assert len(findings_of(analyse([csv_upload("events.csv", text)]), "missing_value")) == 1


def test_duplicate_identifier_points_to_first_occurrence():
    text = (
        POSTBACKS_HEADER
        + "P1,C1,approved,2026-09-01T10:00:00Z,5\nP2,C2,pending,2026-09-01T10:01:00Z,\nP1,C3,rejected,2026-09-01T10:02:00Z,\n"
    )
    [f] = findings_of(analyse([csv_upload("postbacks.csv", text)]), "duplicate_id")
    assert f.row_number == 4 and "row 2" in f.message


def test_invalid_timestamps_are_detected():
    rows = ["2026-09-31T10:00:00Z", "yesterday", "01/09/2026", "2026-09-01 25:00:00"]
    text = EVENTS_HEADER + "".join(f"E{i},click,U1,OBJ-001,{ts},\n" for i, ts in enumerate(rows))
    found = findings_of(analyse([csv_upload("events.csv", text)]), "invalid_timestamp")
    assert [f.row_number for f in found] == [2, 3, 4, 5]


def test_iso_variants_are_accepted():
    rows = [
        "2026-09-01T10:00:00Z",
        "2026-09-01T10:00:00.123+03:00",
        "2026-09-01 10:00:00",
        "2026-09-01",
    ]
    text = EVENTS_HEADER + "".join(f"E{i},click,U1,OBJ-001,{ts},\n" for i, ts in enumerate(rows))
    assert findings_of(analyse([csv_upload("events.csv", text)]), "invalid_timestamp") == []


def test_invalid_numbers_are_detected_but_empty_optional_values_are_not():
    # a decimal comma must be quoted, otherwise the row has one field too many
    text = (
        POSTBACKS_HEADER
        + 'P1,C1,approved,2026-09-01T10:00:00Z,"12,50"\nP2,C2,approved,2026-09-01T10:00:00Z,inf\nP3,C3,rejected,2026-09-01T10:00:00Z,\n'
    )
    found = findings_of(analyse([csv_upload("postbacks.csv", text)]), "invalid_number")
    assert [f.row_number for f in found] == [2, 3]


def test_unsupported_status_is_case_insensitive():
    text = (
        POSTBACKS_HEADER
        + "P1,C1,Approved,2026-09-01T10:00:00Z,\nP2,C2,approved_manual,2026-09-01T10:00:00Z,\n"
    )
    [f] = findings_of(analyse([csv_upload("postbacks.csv", text)]), "unsupported_status")
    assert f.row_number == 3


def test_non_canonical_status_is_a_warning_and_keeps_the_score():
    text = (
        POSTBACKS_HEADER
        + "P1,C1,Approved,2026-09-01T10:00:00Z,\nP2,C2, pending,2026-09-01T10:00:00Z,\n"
        + "P3,C3,rejected,2026-09-01T10:00:00Z,\n"
    )
    result = analyse([csv_upload("postbacks.csv", text)])
    found = findings_of(result, "non_canonical_status")
    assert [(f.severity, f.row_number) for f in found] == [("warning", 2), ("warning", 3)]
    assert findings_of(result, "unsupported_status") == [] and result.quality_score == 100.0


def test_untrimmed_identifier_is_a_warning():
    text = EVENTS_HEADER + "E1,click, U1,OBJ-001,2026-09-01T10:00:00Z,\n"
    result = analyse([csv_upload("events.csv", text)])
    [f] = findings_of(result, "untrimmed_identifier")
    assert f.severity == "warning" and result.quality_score == 100.0


def test_unmapped_identifier_requires_mapping(mapping_text):
    events = (
        EVENTS_HEADER
        + "E1,click,U1,OBJ-099,2026-09-01T10:00:00Z,\nE2,sign_up,U2,,2026-09-01T10:00:00Z,\n"
    )
    alone = analyse([csv_upload("events.csv", events)])
    assert (
        findings_of(alone, "unmapped_identifier") == [] and alone.dimensions["consistency"] is None
    )
    both = analyse([csv_upload("events.csv", events), csv_upload("mapping.csv", mapping_text)])
    [f] = findings_of(both, "unmapped_identifier")
    assert (f.row_number, f.value) == (2, "OBJ-099")
    assert both.dimensions["consistency"] == 0.0  # one filled object_id, not mapped


def test_non_active_mapping_is_a_warning(mapping_text):
    events = EVENTS_HEADER + "E1,click,U1,OBJ-002,2026-09-01T10:00:00Z,\n"
    result = analyse([csv_upload("events.csv", events), csv_upload("mapping.csv", mapping_text)])
    [f] = findings_of(result, "non_active_mapping")
    assert f.severity == "warning" and "paused" in f.message


def test_unsupported_mapping_status_is_not_repeated_for_events():
    mapping = MAPPING_HEADER + "OBJ-001,EXT-1,Offer,Brand,deleted\n"
    events = EVENTS_HEADER + "".join(
        f"E{i},click,U1,OBJ-001,2026-09-01T10:00:00Z,\n" for i in range(5)
    )
    result = analyse([csv_upload("events.csv", events), csv_upload("mapping.csv", mapping)])
    assert len(findings_of(result, "unsupported_status")) == 1
    assert findings_of(result, "non_active_mapping") == []


def test_generic_checks_empty_cells_and_exact_duplicates():
    text = "date,channel,clicks\n2026-09-01,search,10\n2026-09-01,,4\n2026-09-01,search,10\n"
    result = analyse([csv_upload("costs.csv", text)])
    assert [f.row_number for f in findings_of(result, "empty_cell")] == [3]
    [dup] = findings_of(result, "duplicate_row")
    assert dup.row_number == 4 and "row 2" in dup.message


def test_missing_column_fails_every_row():
    text = "postback_id,status\nP1,approved\nP2,pending\n"
    result = analyse([csv_upload("postbacks_export.csv", text)])
    [f] = findings_of(result, "missing_column")
    assert f.affected_rows == 2 and result.quality_score == 0.0


def test_detailed_findings_are_capped_but_counted():
    rows = "".join(f"x{i},\n" for i in range(1500))
    result = analyse([csv_upload("generic.csv", "a,b\n" + rows)])
    fr = result.files[0]
    assert fr.finding_totals[("warning", "empty_cell")] == 1500
    stored = [f for f in fr.findings if f.rule == "empty_cell"]
    assert len(stored) == 1001
    assert [f.affected_rows for f in stored if f.affected_rows > 1] == [500]
