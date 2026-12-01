"""Strict comparisons for SQL verification reports."""

from __future__ import annotations

import re


class TableCountMismatch(ValueError):
    """The database's table row counts differ from the expected seed."""


def _table_counts(report: str, label: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for line_number, line in enumerate(report.splitlines(), 1):
        fields = line.split("\t")
        if len(fields) != 2 or not fields[0] or not re.fullmatch(r"[0-9]+", fields[1]):
            raise TableCountMismatch(
                f"{label} row {line_number} must contain an exact table name and a non-negative count"
            )
        table, count_text = fields
        if table in counts:
            raise TableCountMismatch(f"{label} contains duplicate table name {table!r}")
        counts[table] = int(count_text)
    return counts


def compare_table_counts(expected_report: str, actual_report: str) -> None:
    """Compare exact table-name/count mappings independent of row ordering or locale."""
    expected = _table_counts(expected_report, "expected report")
    actual = _table_counts(actual_report, "actual report")
    missing = sorted(expected.keys() - actual.keys())
    additional = sorted(actual.keys() - expected.keys())
    mismatched = sorted(
        table for table in expected.keys() & actual.keys()
        if expected[table] != actual[table]
    )
    if missing or additional or mismatched:
        details = []
        if missing:
            details.append("missing tables: " + ", ".join(repr(table) for table in missing))
        if additional:
            details.append("additional tables: " + ", ".join(repr(table) for table in additional))
        if mismatched:
            details.append("row-count mismatches: " + ", ".join(
                f"{table!r} expected {expected[table]}, got {actual[table]}"
                for table in mismatched
            ))
        raise TableCountMismatch("; ".join(details))
