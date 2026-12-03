"""Dataset type inference.

The type is inferred from column names first. The file name is used only as a
fallback when no schema has all of its required columns.
"""

from __future__ import annotations

from . import config
from .models import ParsedFile


def infer_dataset_type(parsed: ParsedFile) -> ParsedFile:
    columns = set(parsed.frame.columns)

    # 1. Column-based inference: every required column must be present.
    candidates = []
    for schema in config.SCHEMAS.values():
        if set(schema.required) <= columns:
            matched = len(set(schema.all_columns) & columns)
            candidates.append((matched, len(schema.required), schema.name))
    if candidates:
        candidates.sort(reverse=True)
        parsed.dataset_type = candidates[0][2]
        parsed.inference_method = "columns"
        parsed.missing_columns = ()
        return parsed

    # 2. File-name fallback: the schema is applied and absent columns are reported.
    lowered = parsed.file_name.lower()
    for schema in config.SCHEMAS.values():
        if any(hint in lowered for hint in schema.filename_hints):
            parsed.dataset_type = schema.name
            parsed.inference_method = "filename"
            parsed.missing_columns = tuple(c for c in schema.required if c not in columns)
            return parsed

    # 3. Everything else is checked with the generic rules.
    parsed.dataset_type = config.GENERIC
    parsed.inference_method = "generic"
    parsed.missing_columns = ()
    return parsed
