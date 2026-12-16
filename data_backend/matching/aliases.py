"""Load hand-maintained alias dictionaries (L3).

One CSV file per entity type: columns `alias,standard_name`. A multi-target
alias is the same alias repeated with different standard names — the
resolver never picks between them (ADR-0001). Alias keys are matched after
`normalize`, so case, punctuation and spacing variants hit one entry.
"""

from __future__ import annotations

import csv
from pathlib import Path

from data_backend.matching.entities import APPLIED, UNDERGRAD
from data_backend.matching.normalize import normalize

MATCHING_DIR = Path(__file__).resolve().parent

ALIAS_FILES: dict[str, Path | None] = {
    APPLIED: MATCHING_DIR / "aliases_applied.csv",
    UNDERGRAD: MATCHING_DIR / "aliases_undergrad.csv",  # added by ticket #4
}


def load_alias_table(entity_type: str) -> dict[str, set[str]]:
    """Return {normalized_alias: {standard_name, ...}}; empty if no file yet."""
    path = ALIAS_FILES.get(entity_type)
    if path is None or not path.exists():
        return {}

    table: dict[str, set[str]] = {}
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            alias = (row["alias"] or "").strip()
            standard = (row["standard_name"] or "").strip()
            if not alias or not standard:
                raise ValueError(f"{path.name}: empty alias or standard_name row")
            table.setdefault(normalize(alias), set()).add(standard)
    return table
