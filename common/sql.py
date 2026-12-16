"""SQL statement helpers shared by schema application and check runners.

psycopg's extended protocol rejects multi-statement strings, so callers
route every SQL file through `split_statements` instead of hand-rolling
their own splitting strategy.
"""

from __future__ import annotations


def split_statements(sql: str) -> list[str]:
    """Split a SQL script into executable statements.

    Full-line `--` comments are dropped first so a semicolon inside a
    comment can never break the split. (String literals containing
    semicolons are not supported; none of this repo's SQL has any.)
    """
    lines = [line for line in sql.splitlines() if not line.lstrip().startswith("--")]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]
