"""Run every assertion in db/checks.sql.

Usage: python -m db.run_checks
Exit code 0 only when all checks pass.
"""

from __future__ import annotations

import sys

from common.config import DB_DIR
from common.db import transaction
from psycopg.rows import dict_row


def main() -> int:
    sql = (DB_DIR / "checks.sql").read_text(encoding="utf-8")
    with transaction() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql)
            rows = cur.fetchall()

    failures = 0
    for row in rows:
        flag = "PASS" if row["passed"] else "FAIL"
        print(f"[{flag}] {row['check_name']}: {row['detail']}")
        failures += 0 if row["passed"] else 1

    if failures:
        print(f"\n{failures} check(s) failed")
        return 1
    print(f"\nall {len(rows)} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
