"""Run the SQL assertions in db/checks/.

Usage:
    python -m db.run_checks          # every group
    python -m db.run_checks core     # raw tables only (safe before mapping exists)
    python -m db.run_checks mapping  # mapping invariants and coverage

Exit code 0 only when all selected checks pass.
"""

from __future__ import annotations

import sys
from pathlib import Path

from psycopg.rows import dict_row

from common.db import transaction
from common.sql import split_statements

GROUPS = ("core", "mapping")
CHECKS_DIR = Path(__file__).resolve().parent / "checks"


def main(argv: list[str]) -> int:
    selected = argv[1:] or list(GROUPS)
    unknown = [group for group in selected if group not in GROUPS]
    if unknown:
        print(f"unknown check group(s): {', '.join(unknown)}", file=sys.stderr)
        return 2

    failures = 0
    total = 0
    with transaction() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            for group in selected:
                sql = (CHECKS_DIR / f"{group}.sql").read_text(encoding="utf-8")
                # Execute on this group's dict_row cursor so the final
                # SELECT result is fetchable below.
                for statement in split_statements(sql):
                    cur.execute(statement)
                rows = cur.fetchall()
                print(f"--- {group} ---")
                for row in rows:
                    passed = row.get("passed", False)
                    flag = "PASS" if passed else "FAIL"
                    detail = row.get("detail", "")
                    print(f"[{flag}] {row['check_name']}: {detail}")
                    failures += 0 if passed else 1
                    total += 1

    if failures:
        print(f"\n{failures} of {total} check(s) failed")
        return 1
    print(f"\nall {total} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
