"""Upload validation and CSV parsing.

Raw rows are parsed into memory only; nothing from the uploaded content is
written to disk except the derived findings selected by the rules.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from pathlib import PurePath

import pandas as pd

from . import config
from .models import ParsedFile


class UploadError(ValueError):
    """Raised when an upload violates a limit or cannot be parsed."""

    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class RawUpload:
    file_name: str
    content: bytes


def safe_file_name(name: str | None) -> str:
    """Keep only the final path component of a client-supplied name."""
    base = PurePath((name or "").replace("\\", "/")).name.strip()
    return base[:200] or "unnamed.csv"


def normalise_column(name: str) -> str:
    return "_".join(str(name).strip().lower().split())


def validate_batch(uploads: list[RawUpload]) -> None:
    if not uploads:
        raise UploadError("Select at least one CSV file.", 400)
    if len(uploads) > config.MAX_FILES_PER_SCAN:
        raise UploadError(f"A scan accepts at most {config.MAX_FILES_PER_SCAN} files.", 400)
    names = [u.file_name.lower() for u in uploads]
    if len(set(names)) != len(names):
        raise UploadError("Two selected files have the same name.", 400)
    total = 0
    for upload in uploads:
        if not upload.file_name.lower().endswith(".csv"):
            raise UploadError(f"{upload.file_name}: only .csv files are accepted.", 415)
        size = len(upload.content)
        if size > config.MAX_FILE_BYTES:
            raise UploadError(f"{upload.file_name}: file exceeds the 6 MiB limit.", 413)
        total += size
    if total > config.MAX_SCAN_BYTES:
        raise UploadError("The selected files exceed the 20 MiB limit per scan.", 413)


def _decode(upload: RawUpload) -> str:
    try:
        return upload.content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise UploadError(
            f"{upload.file_name}: the file is not valid UTF-8 (byte {exc.start})."
        ) from exc


def parse_csv(upload: RawUpload) -> ParsedFile:
    """Parse one CSV file with every cell kept as text."""
    text = _decode(upload)
    if not text.strip():
        raise UploadError(f"{upload.file_name}: the file is empty.")

    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        header = next(reader)
    except (StopIteration, csv.Error) as exc:
        raise UploadError(f"{upload.file_name}: the header row cannot be read.") from exc
    columns = [normalise_column(c) for c in header]
    if any(c == "" for c in columns):
        raise UploadError(f"{upload.file_name}: the header contains an empty column name.")
    if len(set(columns)) != len(columns):
        raise UploadError(f"{upload.file_name}: the header contains duplicate column names.")
    if len(columns) > config.MAX_COLUMNS:
        raise UploadError(
            f"{upload.file_name}: {len(columns)} columns exceed the limit of {config.MAX_COLUMNS}."
        )

    rows: list[list[str]] = []
    width = len(columns)
    try:
        for record in reader:
            if not record or (len(record) == 1 and record[0] == "" and width > 1):
                continue  # blank line
            if len(record) != width:
                raise UploadError(
                    f"{upload.file_name}: malformed CSV, line {reader.line_num} has {len(record)} fields "
                    f"instead of {width}."
                )
            rows.append(record)
            if len(rows) > config.MAX_DATA_ROWS:
                raise UploadError(
                    f"{upload.file_name}: data rows exceed the limit of {config.MAX_DATA_ROWS}."
                )
    except csv.Error as exc:
        raise UploadError(
            f"{upload.file_name}: malformed CSV near line {reader.line_num} ({exc})."
        ) from exc

    frame = pd.DataFrame(rows, columns=columns, dtype=str)
    if len(frame) == 0:
        raise UploadError(f"{upload.file_name}: the file has a header but no data rows.")
    return ParsedFile(file_name=upload.file_name, size_bytes=len(upload.content), frame=frame)


def parse_batch(uploads: list[RawUpload]) -> list[ParsedFile]:
    validate_batch(uploads)
    return [parse_csv(u) for u in uploads]
