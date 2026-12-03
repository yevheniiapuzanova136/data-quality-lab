"""FR1, FR2, NFR limits: upload validation, CSV parsing and dataset type inference."""

from __future__ import annotations

import pytest

from app import config
from app.inference import infer_dataset_type
from app.ingest import RawUpload, UploadError, parse_batch, parse_csv, safe_file_name
from tests.conftest import EVENTS_HEADER, MAPPING_HEADER, POSTBACKS_HEADER, csv_upload


def test_rejects_more_than_five_files():
    files = [csv_upload(f"f{i}.csv", "a\n1\n") for i in range(6)]
    with pytest.raises(UploadError, match="at most 5"):
        parse_batch(files)


def test_rejects_file_larger_than_limit():
    big = RawUpload("big.csv", b"a\n" + b"1\n" * (config.MAX_FILE_BYTES // 2))
    with pytest.raises(UploadError) as err:
        parse_batch([big])
    assert err.value.status_code == 413


def test_rejects_total_size_above_scan_limit():
    chunk = b"a\n" + b"1\n" * (config.MAX_FILE_BYTES // 2 - 10)
    files = [RawUpload(f"f{i}.csv", chunk) for i in range(4)]
    with pytest.raises(UploadError, match="20 MiB"):
        parse_batch(files)


def test_rejects_non_csv_extension():
    with pytest.raises(UploadError) as err:
        parse_batch([csv_upload("data.xlsx", "a\n1\n")])
    assert err.value.status_code == 415


def test_rejects_invalid_utf8():
    with pytest.raises(UploadError, match="UTF-8"):
        parse_csv(RawUpload("latin.csv", "name\nVilnius \xe0\n".encode("latin-1")))


def test_accepts_utf8_with_bom():
    parsed = parse_csv(RawUpload("bom.csv", "\ufeffa,b\n1,2\n".encode("utf-8")))
    assert list(parsed.frame.columns) == ["a", "b"]


@pytest.mark.parametrize(
    "text,message",
    [
        ("", "empty"),
        ("a,b\n", "no data rows"),
        ("a,a\n1,2\n", "duplicate column"),
        ("a,,c\n1,2,3\n", "empty column name"),
        ("a,b\n1,2,3\n", "malformed"),
    ],
)
def test_rejects_unreadable_structure(text, message):
    with pytest.raises(UploadError, match=message):
        parse_csv(csv_upload("x.csv", text))


def test_rejects_too_many_columns():
    header = ",".join(f"c{i}" for i in range(config.MAX_COLUMNS + 1))
    row = ",".join("1" for _ in range(config.MAX_COLUMNS + 1))
    with pytest.raises(UploadError, match="columns exceed"):
        parse_csv(csv_upload("wide.csv", f"{header}\n{row}\n"))


def test_rejects_too_many_rows():
    text = "a\n" + "1\n" * (config.MAX_DATA_ROWS + 1)
    with pytest.raises(UploadError, match="data rows exceed"):
        parse_csv(csv_upload("long.csv", text))


def test_accepts_exactly_the_row_and_column_limits():
    header = ",".join(f"c{i}" for i in range(config.MAX_COLUMNS))
    body = "\n".join(
        ",".join("1" for _ in range(config.MAX_COLUMNS)) for _ in range(config.MAX_DATA_ROWS)
    )
    parsed = parse_csv(csv_upload("limits.csv", f"{header}\n{body}\n"))
    assert parsed.rows == config.MAX_DATA_ROWS and parsed.columns == config.MAX_COLUMNS


def test_keeps_values_as_text():
    parsed = parse_csv(csv_upload("t.csv", "id,code\n1,007\n2,NA\n"))
    assert parsed.frame.loc[0, "code"] == "007" and parsed.frame.loc[1, "code"] == "NA"


def test_header_names_are_normalised():
    parsed = parse_csv(csv_upload("t.csv", " Event ID ,Timestamp\n1,2\n"))
    assert list(parsed.frame.columns) == ["event_id", "timestamp"]


def test_safe_file_name_strips_paths():
    assert safe_file_name("../../etc/passwd.csv") == "passwd.csv"
    assert safe_file_name("C:\\Users\\a\\events.csv") == "events.csv"


@pytest.mark.parametrize(
    "name,header,expected",
    [
        ("a.csv", EVENTS_HEADER, "events"),
        ("b.csv", POSTBACKS_HEADER, "postbacks"),
        ("c.csv", MAPPING_HEADER, "mapping"),
        ("d.csv", "date,channel,clicks\n", "generic"),
    ],
)
def test_infers_type_from_columns(name, header, expected):
    sample = {
        "events": "E1,click,U1,OBJ-001,2026-09-01T10:00:00Z,\n",
        "postbacks": "P1,C1,approved,2026-09-01T10:00:00Z,1\n",
        "mapping": "OBJ-001,EXT-1,Offer,Brand,active\n",
        "generic": "2026-09-01,search,10\n",
    }[expected]
    parsed = infer_dataset_type(parse_csv(csv_upload(name, header + sample)))
    assert parsed.dataset_type == expected
    assert parsed.inference_method == ("generic" if expected == "generic" else "columns")


def test_columns_take_priority_over_file_name():
    parsed = infer_dataset_type(
        parse_csv(csv_upload("events.csv", MAPPING_HEADER + "OBJ-1,E,O,P,active\n"))
    )
    assert parsed.dataset_type == "mapping"


def test_file_name_fallback_reports_missing_columns():
    parsed = infer_dataset_type(
        parse_csv(csv_upload("daily_postbacks.csv", "postback_id,status\nP1,approved\n"))
    )
    assert parsed.dataset_type == "postbacks" and parsed.inference_method == "filename"
    assert parsed.missing_columns == ("click_id", "timestamp")
