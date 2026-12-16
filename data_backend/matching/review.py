"""Stratified review sampling, decision write-back, and accuracy reporting.

Workflow (ticket #6):
    python -m data_backend.matching.review --generate   # sample + review CSV
    # a human fills reviewer_decision / final_standard_name / reason
    python -m data_backend.matching.review --apply      # write back + report

Layers, 10 rows each at seed=42:
    fuzzy_auto    L4 auto-passed (score>=0.95, margin ok) — precision sample
    review_queue  needs_review=true — resolvability sample
    unmatched     no candidate reached the floor — residual sample
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from pathlib import Path

import psycopg

REVIEW_CSV = Path(__file__).resolve().parents[1] / "school_mapping_review.csv"
SAMPLES_PER_LAYER = 10

LAYER_QUERIES = {
    "fuzzy_auto": (
        "SELECT raw_name, entity_type, standard_name, confidence, candidates "
        "FROM school_mapping "
        "WHERE match_method = 'fuzzy' AND needs_review = FALSE "
        "AND standard_name IS NOT NULL "
        "ORDER BY raw_name, entity_type"
    ),
    "review_queue": (
        "SELECT raw_name, entity_type, standard_name, confidence, candidates "
        "FROM school_mapping WHERE needs_review = TRUE "
        "ORDER BY raw_name, entity_type"
    ),
    "unmatched": (
        "SELECT raw_name, entity_type, standard_name, confidence, candidates "
        "FROM school_mapping WHERE match_method = 'unmatched' "
        "ORDER BY raw_name, entity_type"
    ),
}

CSV_COLUMNS = (
    "sample_no",
    "layer",
    "entity_type",
    "raw_name",
    "current_standard_name",
    "candidates",
    "suggestion",
    "reviewer_decision",
    "final_standard_name",
    "reason",
    "reviewed_at",
)

DECISION_CONFIRM = "confirm_match"
DECISION_CHANGE = "change"
DECISION_KEEP = "keep_unmatched"
DECISIONS = (DECISION_CONFIRM, DECISION_CHANGE, DECISION_KEEP)


def sample_review_rows(conn: psycopg.Connection, seed: int = 42) -> list[dict]:
    """Stratified 10/10/10 sample, deterministic for a given seed."""
    rng = random.Random(seed)
    sampled: list[dict] = []
    for layer, query in LAYER_QUERIES.items():
        rows = conn.execute(query).fetchall()
        for row in rng.sample(rows, min(SAMPLES_PER_LAYER, len(rows))):
            sampled.append({**row, "layer": layer})
    return sampled


def _candidate_list(row: dict) -> list[dict]:
    candidates = row["candidates"]
    if isinstance(candidates, list):
        return candidates          # psycopg already decoded the JSONB column
    return json.loads(candidates) if candidates else []


def _suggestion(row: dict) -> str:
    if row["layer"] == "fuzzy_auto":
        return row["standard_name"] or ""
    if row["layer"] == "review_queue":
        candidates = _candidate_list(row)
        if candidates:
            return candidates[0]["standard_name"]
    return ""


def generate_review_csv(conn: psycopg.Connection, path: Path) -> list[dict]:
    rows = sample_review_rows(conn)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for no, row in enumerate(rows, start=1):
            writer.writerow(
                {
                    "sample_no": no,
                    "layer": row["layer"],
                    "entity_type": row["entity_type"],
                    "raw_name": row["raw_name"],
                    "current_standard_name": row["standard_name"] or "",
                    "candidates": row["candidates"],
                    "suggestion": _suggestion(row),
                    "reviewer_decision": "",
                    "final_standard_name": "",
                    "reason": "",
                    "reviewed_at": "",
                }
            )
    return rows


def _standard_exists(conn: psycopg.Connection, entity_type: str, name: str) -> bool:
    table = "school_rank" if entity_type == "applied_school" else "soft_rank"
    row = conn.execute(
        f"SELECT 1 FROM {table} WHERE standard_name = %s", (name,)
    ).fetchone()
    return row is not None


def apply_decisions(
    conn: psycopg.Connection, decisions: list[dict]
) -> list[dict]:
    """Write human decisions back to school_mapping as match_method='manual'."""
    applied: list[dict] = []
    with conn.transaction():
        for decision in decisions:
            action = decision["reviewer_decision"]
            if action not in DECISIONS:
                raise ValueError(f"unknown reviewer_decision: {action!r}")

            raw_name = decision["raw_name"]
            entity_type = decision["entity_type"]
            final = (decision.get("final_standard_name") or "").strip()

            if action == DECISION_CONFIRM:
                if not final:
                    # Confirming what the pipeline already resolved.
                    current = conn.execute(
                        "SELECT standard_name FROM school_mapping "
                        "WHERE raw_name = %s AND entity_type = %s",
                        (raw_name, entity_type),
                    ).fetchone()
                    if current is None:
                        raise ValueError(
                            f"no mapping row for {raw_name!r} ({entity_type})"
                        )
                    final = current["standard_name"] or ""
                if not final:
                    raise ValueError(
                        f"cannot confirm_match with empty current name: {raw_name!r}"
                    )
            if action in (DECISION_CONFIRM, DECISION_CHANGE):
                if not final:
                    raise ValueError(
                        f"{action} requires final_standard_name: {raw_name!r}"
                    )
                if not _standard_exists(conn, entity_type, final):
                    raise ValueError(
                        f"final_standard_name {final!r} is not in the reference set "
                        f"for {entity_type}"
                    )

            if final:
                # Refresh rank fields from the reference so a changed verdict
                # carries the new school's band, not the old row's stale one.
                if entity_type == "applied_school":
                    rank = conn.execute(
                        "SELECT rank_band AS band, NULL::text AS rank_text "
                        "FROM school_rank WHERE standard_name = %s",
                        (final,),
                    ).fetchone()
                else:
                    rank = conn.execute(
                        "SELECT tier AS band, rank_text "
                        "FROM soft_rank WHERE standard_name = %s",
                        (final,),
                    ).fetchone()
                conn.execute(
                    "UPDATE school_mapping SET match_method = 'manual', "
                    "standard_name = %s, rank_band = %s, rank_text = %s, "
                    "needs_review = FALSE, reviewed = TRUE, "
                    "confidence = 1.0, updated_at = now() "
                    "WHERE raw_name = %s AND entity_type = %s",
                    (final, rank["band"], rank["rank_text"], raw_name, entity_type),
                )
            else:
                # Human looked at it and there is nothing to resolve to.
                conn.execute(
                    "UPDATE school_mapping SET needs_review = FALSE, "
                    "reviewed = TRUE, updated_at = now() "
                    "WHERE raw_name = %s AND entity_type = %s",
                    (raw_name, entity_type),
                )
            applied.append(decision)
    return applied


def accuracy_report(conn: psycopg.Connection, csv_path: Path) -> dict[str, dict]:
    """Per-layer accuracy, grouped by the layer recorded at sampling time.

    Grouping must use the review CSV: once a decision is applied the row's
    match_method changes (e.g. fuzzy -> manual), so the live table can no
    longer tell which layer a sample came from.
    """
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        rows = [r for r in csv.DictReader(handle) if r["reviewer_decision"]]

    flags_by_layer: dict[str, list[bool]] = {}
    for row in rows:
        current = conn.execute(
            "SELECT standard_name FROM school_mapping "
            "WHERE raw_name = %s AND entity_type = %s",
            (row["raw_name"], row["entity_type"]),
        ).fetchone()
        resolved = current is not None and current["standard_name"] is not None
        flags_by_layer.setdefault(row["layer"], []).append(resolved)

    report: dict[str, dict] = {}
    for layer, flags in flags_by_layer.items():
        report[layer] = {
            "reviewed": len(flags),
            "resolved": sum(flags),
            "accuracy": (sum(flags) / len(flags)) if flags else None,
        }
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--generate", action="store_true", help="sample and write the review CSV"
    )
    parser.add_argument(
        "--apply", action="store_true", help="apply decisions from the review CSV"
    )
    parser.add_argument("--csv", type=Path, default=REVIEW_CSV)
    args = parser.parse_args()

    from common.db import connect

    with connect() as conn:
        if args.generate:
            rows = generate_review_csv(conn, args.csv)
            by_layer: dict[str, int] = {}
            for row in rows:
                by_layer[row["layer"]] = by_layer.get(row["layer"], 0) + 1
            print(f"wrote {len(rows)} rows to {args.csv} ({by_layer})")
            print("a human now fills reviewer_decision / final_standard_name / reason")
            return 0
        if args.apply:
            with args.csv.open(encoding="utf-8-sig", newline="") as handle:
                decisions = [
                    {
                        "raw_name": row["raw_name"],
                        "entity_type": row["entity_type"],
                        "reviewer_decision": row["reviewer_decision"],
                        "final_standard_name": row["final_standard_name"],
                        "reason": row["reason"],
                    }
                    for row in csv.DictReader(handle)
                    if row["reviewer_decision"]
                ]
            applied = apply_decisions(conn, decisions)
            print(f"applied {len(applied)} decisions")
            report = accuracy_report(conn, args.csv)
            for layer, data in report.items():
                accuracy = data["accuracy"]
                pct = f"{accuracy:.0%}" if accuracy is not None else "n/a"
                print(f"{layer}: {data['resolved']}/{data['reviewed']} resolved ({pct})")
            return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
