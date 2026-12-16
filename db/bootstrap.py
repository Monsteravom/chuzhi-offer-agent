"""One-command data baseline: wait for the database, seed it, run core checks.

Usage: python -m db.bootstrap
Exit code 0 only when the database is reachable, seeding succeeds, and every
core assertion passes.
"""

from __future__ import annotations

import sys
import time

from common.db import connect
from db.run_checks import main as run_checks
from db.seed import seed


def wait_for_database(timeout_seconds: float = 60.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with connect() as conn:
                conn.execute("SELECT 1")
            return
        except Exception as error:  # noqa: BLE001 - retry any connect failure
            last_error = error
            time.sleep(1.0)
    raise SystemExit(
        f"database not reachable after {timeout_seconds:.0f}s: {last_error}"
    )


def main() -> int:
    wait_for_database()
    seed()
    return run_checks(["bootstrap", "core"])


if __name__ == "__main__":
    sys.exit(main())
