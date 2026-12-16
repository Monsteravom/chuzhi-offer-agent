"""Seam tests for stratified review sampling, write-back, and accuracy."""

from __future__ import annotations

import pytest

from data_backend.matching.build import build_all
from data_backend.matching.resolver import APPLIED, load_resolver
from data_backend.matching.build import build_all
from data_backend.matching.review import (
    apply_decisions,
    accuracy_report,
    sample_review_rows,
)
pytestmark = pytest.mark.integration


@pytest.fixture()
def built_mapping(db):
    """Fresh mapping per test: each test sees pristine 10/10/10 layers.

    The fuzzy_auto layer has only ~11 members in total, so sharing one
    mapping across tests lets earlier tests consume rows from later ones.
    """
    build_all(db, load_resolver(db), preserve_reviewed=False)
    return db


def test_sampling_is_stratified_10_10_10_and_deterministic(built_mapping):
    first = sample_review_rows(built_mapping, seed=42)
    second = sample_review_rows(built_mapping, seed=42)
    assert first == second
    assert len(first) == 30

    by_layer: dict[str, int] = {}
    for row in first:
        by_layer[row["layer"]] = by_layer.get(row["layer"], 0) + 1
    assert by_layer == {
        "fuzzy_auto": 10,
        "review_queue": 10,
        "unmatched": 10,
    }


def test_sample_seeds_differ(built_mapping):
    a = sample_review_rows(built_mapping, seed=42)
    b = sample_review_rows(built_mapping, seed=7)
    assert a != b


def test_apply_writes_manual_decisions(built_mapping):
    rows = sample_review_rows(built_mapping, seed=42)
    fuzzy_row = next(r for r in rows if r["layer"] == "fuzzy_auto")
    unmatched_row = next(r for r in rows if r["layer"] == "unmatched")

    decisions = [
        {
            "raw_name": fuzzy_row["raw_name"],
            "entity_type": fuzzy_row["entity_type"],
            "reviewer_decision": "confirm_match",
            "final_standard_name": fuzzy_row["standard_name"],
            "reason": "typo variant, clearly the same school",
        },
        {
            "raw_name": unmatched_row["raw_name"],
            "entity_type": unmatched_row["entity_type"],
            "reviewer_decision": "keep_unmatched",
            "final_standard_name": "",
            "reason": "overseas school, not in mainland rank",
        },
    ]
    applied = apply_decisions(built_mapping, decisions)

    assert {d["raw_name"] for d in applied} == {
        fuzzy_row["raw_name"],
        unmatched_row["raw_name"],
    }

    updated = built_mapping.execute(
        "SELECT match_method, standard_name, needs_review, reviewed, confidence "
        "FROM school_mapping WHERE raw_name = %s AND entity_type = %s",
        (fuzzy_row["raw_name"], fuzzy_row["entity_type"]),
    ).fetchone()
    assert updated["match_method"] == "manual"
    assert updated["standard_name"] == fuzzy_row["standard_name"]
    assert updated["needs_review"] is False
    assert updated["reviewed"] is True
    assert float(updated["confidence"]) == 1.0

    kept = built_mapping.execute(
        "SELECT match_method, standard_name, needs_review, reviewed "
        "FROM school_mapping WHERE raw_name = %s AND entity_type = %s",
        (unmatched_row["raw_name"], unmatched_row["entity_type"]),
    ).fetchone()
    assert kept["standard_name"] is None
    assert kept["needs_review"] is False
    assert kept["reviewed"] is True
    assert kept["match_method"] == "unmatched"


def test_apply_rejects_change_to_unknown_standard(built_mapping):
    rows = sample_review_rows(built_mapping, seed=42)
    review_row = next(r for r in rows if r["layer"] == "review_queue")

    with pytest.raises(ValueError, match="not in the reference set"):
        apply_decisions(
            built_mapping,
            [
                {
                    "raw_name": review_row["raw_name"],
                    "entity_type": review_row["entity_type"],
                    "reviewer_decision": "change",
                    "final_standard_name": "Not A Real University",
                    "reason": "test",
                }
            ],
        )


def test_build_rebuild_preserves_manual_decisions(built_mapping):
    rows = sample_review_rows(built_mapping, seed=42)
    fuzzy_row = next(r for r in rows if r["layer"] == "fuzzy_auto")
    apply_decisions(
        built_mapping,
        [
            {
                "raw_name": fuzzy_row["raw_name"],
                "entity_type": fuzzy_row["entity_type"],
                "reviewer_decision": "confirm_match",
                "final_standard_name": "",
                "reason": "confirmed by human",
            }
        ],
    )

    # Rebuilding must not wipe the human verdict (production default).
    build_all(built_mapping, load_resolver(built_mapping))

    row = built_mapping.execute(
        "SELECT match_method, standard_name, reviewed, needs_review "
        "FROM school_mapping WHERE raw_name = %s AND entity_type = %s",
        (fuzzy_row["raw_name"], fuzzy_row["entity_type"]),
    ).fetchone()
    assert row["match_method"] == "manual"
    assert row["standard_name"] == fuzzy_row["standard_name"]
    assert row["reviewed"] is True


def test_accuracy_report_counts_by_layer(built_mapping, tmp_path):
    from data_backend.matching.review import generate_review_csv

    csv_path = tmp_path / "review.csv"
    sample_review_rows(built_mapping, seed=42)
    generate_review_csv(built_mapping, csv_path)

    import csv as csv_mod

    # Simulate the human filling the file on disk, exactly as the CLI flow does.
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv_mod.DictReader(handle))
    for row in rows:
        row["reviewer_decision"] = (
            "confirm_match" if row["layer"] == "fuzzy_auto" else "keep_unmatched"
        )
        row["final_standard_name"] = row["current_standard_name"]
        row["reason"] = "bulk test"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv_mod.DictWriter(handle, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        decisions = [
            {
                "raw_name": row["raw_name"],
                "entity_type": row["entity_type"],
                "reviewer_decision": row["reviewer_decision"],
                "final_standard_name": row["final_standard_name"],
                "reason": row["reason"],
            }
            for row in csv_mod.DictReader(handle)
            if row["reviewer_decision"]
        ]
    apply_decisions(built_mapping, decisions)

    report = accuracy_report(built_mapping, csv_path)
    assert report["fuzzy_auto"]["resolved"] == 10
    assert report["review_queue"]["resolved"] == 0
    assert report["unmatched"]["resolved"] == 0
    assert set(report) == {"fuzzy_auto", "review_queue", "unmatched"}
