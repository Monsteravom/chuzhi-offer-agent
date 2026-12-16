"""Seam tests for building school_mapping and exporting the CSV."""

from __future__ import annotations

import csv

import pytest

from data_backend.matching.build import build_all, coverage_stats, export_csv
from data_backend.matching.resolver import APPLIED, UNDERGRAD, load_resolver

pytestmark = pytest.mark.integration


def test_build_writes_exactly_one_row_per_distinct_raw_name(db, resolver):
    build_all(db, resolver)

    for entity, column in (
        (APPLIED, "school_name"),
        (UNDERGRAD, "undergraduate_school_name"),
    ):
        expected = db.execute(
            f"SELECT count(DISTINCT {column}) AS n FROM applications "
            f"WHERE {column} IS NOT NULL"
        ).fetchone()["n"]
        actual = db.execute(
            "SELECT count(*) AS n FROM school_mapping WHERE entity_type = %s",
            (entity,),
        ).fetchone()["n"]
        assert actual == expected, entity


def test_unmatched_raw_names_get_the_sentinel_method(db, resolver):
    build_all(db, resolver)

    # PENNSTATE has no expansion in the reference set, so the alias file
    # deliberately omits it: it must stay unmatched, not silently resolved.
    row = db.execute(
        "SELECT * FROM school_mapping WHERE raw_name = 'PENNSTATE' AND entity_type = %s",
        (APPLIED,),
    ).fetchone()
    assert row is not None
    assert row["match_method"] == "unmatched"
    assert row["standard_name"] is None
    assert row["needs_review"] is False


def test_coverage_stats_reports_per_side_numbers(db, resolver):
    build_all(db, resolver)

    stats = coverage_stats(db)
    applied = stats[APPLIED]
    undergrad = stats[UNDERGRAD]
    assert applied["rows"] == applied["methods"].get("unmatched", 0) + sum(
        n for m, n in applied["methods"].items() if m != "unmatched"
    )
    # L3 alias layer landed (ticket #3): abbreviations resolve, unique-name
    # coverage is far above the L1+L2 baseline but below the final target.
    assert "alias" in applied["methods"]
    assert applied["coverage"] > 0.20
    assert undergrad["rows"] > 0


def test_export_csv_contains_required_columns(db, resolver, tmp_path):
    build_all(db, resolver)
    path = tmp_path / "school_mapping.csv"

    export_csv(db, path)

    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        header = reader.fieldnames
        first = next(reader)
    for column in (
        "raw_name",
        "standard_name",
        "rank_band",
        "match_method",
        "confidence",
        "needs_review",
        "entity_type",
        "rank_text",
        "candidates",
    ):
        assert column in header
    assert first["raw_name"] and first["match_method"]


def test_load_resolver_after_reload_is_deterministic(db):
    build_all(db, load_resolver(db))
    before = db.execute(
        "SELECT raw_name, entity_type, match_method FROM school_mapping "
        "ORDER BY entity_type, raw_name"
    ).fetchall()
    build_all(db, load_resolver(db))
    after = db.execute(
        "SELECT raw_name, entity_type, match_method FROM school_mapping "
        "ORDER BY entity_type, raw_name"
    ).fetchall()
    assert before == after
