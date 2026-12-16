"""Load the three raw files into PostgreSQL. Idempotent: truncates and reloads.

Usage: python -m db.seed
"""

from __future__ import annotations

import csv
import json

from common.config import COUNTRY, DATA_DIR
from common.db import apply_schema, transaction

APPLICATION_COLUMNS = (
    "id",
    "application_result",
    "admission_year",
    "admission_semester",
    "degree",
    "major",
    "school_name",
    "result_school_country",
    "undergraduate_school_rank",
    "undergraduate_school_name",
    "undergraduate_major",
    "undergraduate_gpa_rank",
    "graduate_school_name",
    "graduate_major",
    "graduate_gpa_rank",
    "graduate_school_rank",
    "specific_program_name",
    "t_individual_total",
    "g_individual_total",
    "additional_background_info",
)

EXPECTED_COUNTS = {
    "applications": 9191,
    "school_rank": 382,
    "soft_rank": 839,
}


def load_applications() -> list[tuple]:
    records = json.loads(
        (DATA_DIR / "application_details.json").read_text(encoding="utf-8")
    )
    return [tuple(record.get(col) for col in APPLICATION_COLUMNS) for record in records]


def load_school_rank() -> list[tuple]:
    mapping = json.loads((DATA_DIR / "school_rank.json").read_text(encoding="utf-8"))
    return [(name, band) for name, band in mapping.items()]


def load_soft_rank() -> list[tuple]:
    rows: list[tuple] = []
    with (DATA_DIR / "软科总榜单.csv").open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            rows.append(
                (
                    row["学校名称"],
                    row["排名"] or None,
                    row["英文名称"] or None,
                    row["评价"] or None,
                    row["省市"] or None,
                    row["类型"] or None,
                )
            )
    return rows


def seed() -> None:
    applications = load_applications()
    school_rank = load_school_rank()
    soft_rank = load_soft_rank()

    placeholders = ", ".join(["%s"] * len(APPLICATION_COLUMNS))
    insert_applications = (
        f"INSERT INTO applications ({', '.join(APPLICATION_COLUMNS)}) "
        f"VALUES ({placeholders})"
    )

    with transaction() as conn:
        apply_schema(conn)
        with conn.cursor() as cur:
            cur.execute("TRUNCATE applications, school_rank, soft_rank")
            cur.executemany(insert_applications, applications)
            cur.executemany(
                "INSERT INTO school_rank (standard_name, rank_band) VALUES (%s, %s)",
                school_rank,
            )
            cur.executemany(
                "INSERT INTO soft_rank "
                "(standard_name, rank_text, english_name, tier, province, school_type) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                soft_rank,
            )
            cur.execute("SELECT count(*) AS n, count(*) FILTER (WHERE result_school_country = %s) AS us FROM applications", (COUNTRY,))
            stats = cur.fetchone()
            cur.execute("SELECT count(*) AS n FROM applications WHERE school_name IS NULL")
            null_schools = cur.fetchone()["n"]

    print(f"applications: {stats['n']} rows ({null_schools} with NULL school_name)")
    print(f"school_rank:  {len(school_rank)} rows")
    print(f"soft_rank:    {len(soft_rank)} rows")
    print(f"country '{COUNTRY}': {stats['us']} rows")

    assert stats["n"] == EXPECTED_COUNTS["applications"], "application row count mismatch"
    assert len(school_rank) == EXPECTED_COUNTS["school_rank"], "school_rank row count mismatch"
    assert len(soft_rank) == EXPECTED_COUNTS["soft_rank"], "soft_rank row count mismatch"
    print("seed OK")


if __name__ == "__main__":
    seed()
