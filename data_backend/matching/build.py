"""Build school_mapping rows and export the mapping CSV.

Usage:
    python -m data_backend.matching.build
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from common.db import transaction
from data_backend.matching.resolver import (
    APPLIED,
    UNDERGRAD,
    SchoolResolver,
    load_resolver,
)

CSV_COLUMNS = (
    "raw_name",
    "entity_type",
    "standard_name",
    "rank_band",
    "rank_text",
    "match_method",
    "confidence",
    "needs_review",
    "candidates",
)

RAW_NAME_COLUMN = {
    APPLIED: "school_name",
    UNDERGRAD: "undergraduate_school_name",
}

INSERT = (
    "INSERT INTO school_mapping "
    "(raw_name, entity_type, standard_name, rank_band, rank_text, "
    " match_method, confidence, needs_review, candidates) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
)


def distinct_raw_names(conn: psycopg.Connection, entity_type: str) -> list[str]:
    column = RAW_NAME_COLUMN[entity_type]
    rows = conn.execute(
        f"SELECT DISTINCT {column} AS raw FROM applications "
        f"WHERE {column} IS NOT NULL ORDER BY raw"
    ).fetchall()
    return [row["raw"] for row in rows]


def mapping_rows(conn: psycopg.Connection, resolver: SchoolResolver) -> list[tuple]:
    rows: list[tuple] = []
    for entity_type in (APPLIED, UNDERGRAD):
        for raw in distinct_raw_names(conn, entity_type):
            r = resolver.resolve(raw, entity_type)
            candidates = json.dumps(
                [
                    {"standard_name": c.standard_name, "score": c.score}
                    for c in r.candidates
                ],
                ensure_ascii=False,
            )
            rows.append(
                (
                    raw,
                    entity_type,
                    r.standard_name,
                    r.rank_band,
                    r.rank_text,
                    r.match_method,
                    r.confidence,
                    r.needs_review,
                    candidates,
                )
            )
    return rows


PRESERVED_COLUMNS = (
    "raw_name",
    "entity_type",
    "standard_name",
    "rank_band",
    "rank_text",
    "match_method",
    "confidence",
    "needs_review",
    "reviewed",
    "candidates",
)

PRESERVED_UPSERT = (
    "INSERT INTO school_mapping "
    "(" + ", ".join(PRESERVED_COLUMNS) + ") "
    "VALUES (" + ", ".join(["%s"] * len(PRESERVED_COLUMNS)) + ") "
    "ON CONFLICT (raw_name, entity_type) DO UPDATE SET "
    "match_method = EXCLUDED.match_method, "
    "standard_name = EXCLUDED.standard_name, "
    "rank_band = EXCLUDED.rank_band, "
    "rank_text = EXCLUDED.rank_text, "
    "confidence = EXCLUDED.confidence, "
    "needs_review = EXCLUDED.needs_review, "
    "reviewed = EXCLUDED.reviewed, "
    "candidates = EXCLUDED.candidates, "
    "updated_at = now()"
)


def build_all(
    conn: psycopg.Connection, resolver: SchoolResolver,
    preserve_reviewed: bool = True,
) -> None:
    rows = mapping_rows(conn, resolver)
    # Human verdicts (reviewed rows) survive rebuilds: capture, rebuild, restore.
    # Tests pass preserve_reviewed=False for a pristine pipeline state.
    preserved: list[dict] = []
    if preserve_reviewed:
        preserved = conn.execute(
            "SELECT " + ", ".join(PRESERVED_COLUMNS)
            + " FROM school_mapping WHERE reviewed = TRUE"
        ).fetchall()
    preserved_tuples = []
    for row in preserved:
        values = [row[col] for col in PRESERVED_COLUMNS]
        # psycopg hands JSONB back as a list/dict; re-serialize for insert.
        values = [json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v for v in values]
        preserved_tuples.append(tuple(values))

    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute("DELETE FROM school_mapping")
            cur.executemany(INSERT, rows)
            cur.executemany(PRESERVED_UPSERT, preserved_tuples)


def coverage_stats(conn: psycopg.Connection) -> dict[str, dict]:
    rows = conn.execute(
        "SELECT entity_type, match_method, count(*) AS n, "
        "count(*) FILTER (WHERE standard_name IS NOT NULL) AS resolved "
        "FROM school_mapping GROUP BY entity_type, match_method"
    ).fetchall()

    stats: dict[str, dict] = {}
    for entity_type in (APPLIED, UNDERGRAD):
        entity_rows = [r for r in rows if r["entity_type"] == entity_type]
        total = sum(r["n"] for r in entity_rows)
        resolved = sum(r["resolved"] for r in entity_rows)
        stats[entity_type] = {
            "rows": total,
            "resolved": resolved,
            "coverage": (resolved / total) if total else 0.0,
            "methods": {r["match_method"]: r["n"] for r in entity_rows},
        }
    return stats


def export_csv(conn: psycopg.Connection, path: Path) -> None:
    rows = conn.execute(
        "SELECT raw_name, entity_type, standard_name, rank_band, rank_text, "
        "match_method, confidence, needs_review, candidates "
        "FROM school_mapping ORDER BY entity_type, raw_name"
    ).fetchall()
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(CSV_COLUMNS)
        for row in rows:
            writer.writerow(
                (
                    row["raw_name"],
                    row["entity_type"],
                    row["standard_name"] or "",
                    row["rank_band"] or "",
                    row["rank_text"] or "",
                    row["match_method"],
                    "" if row["confidence"] is None else f"{row['confidence']:.3f}",
                    "true" if row["needs_review"] else "false",
                    row["candidates"],
                )
            )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--csv",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "school_mapping.csv",
        help="export path (default: data_backend/school_mapping.csv)",
    )
    args = parser.parse_args()

    with transaction() as conn:
        build_all(conn, load_resolver(conn))
        export_csv(conn, args.csv)
        stats = coverage_stats(conn)

    for entity_type, data in stats.items():
        methods = ", ".join(f"{m}={n}" for m, n in sorted(data["methods"].items()))
        print(
            f"{entity_type}: {data['rows']} raw names, "
            f"coverage {data['coverage']:.1%} ({methods})"
        )
    print(f"exported: {args.csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
