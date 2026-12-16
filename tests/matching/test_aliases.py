"""Guard tests for the hand-maintained alias dictionaries."""

from __future__ import annotations

import csv
import re

import pytest

from data_backend.matching.aliases import (
    ALIAS_FILES,
    load_alias_table,
)
from data_backend.matching.normalize import normalize
from data_backend.matching.resolver import APPLIED, UNDERGRAD, load_resolver

pytestmark = pytest.mark.integration


def _alias_rows(entity: str) -> list[tuple[str, str]]:
    path = ALIAS_FILES.get(entity)
    if path is None or not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as handle:
        return [(row["alias"], row["standard_name"]) for row in csv.DictReader(handle)]


def test_high_frequency_abbreviations_are_covered():
    keys = {normalize(alias) for alias, _ in _alias_rows(APPLIED)}
    for abbreviation in (
        "CMU",
        "USC",
        "NEU",
        "UCSD",
        "UIUC",
        "NYU.TANDON",
        "哥大",
        "UT Austin",
        "UW-Madison",
    ):
        assert normalize(abbreviation) in keys, abbreviation


def test_alias_targets_exist_in_reference_set(db):
    refs = load_resolver(db)
    known = {ref.standard_name for ref in refs._refs[APPLIED]} | {
        ref.standard_name for ref in refs._refs[UNDERGRAD]
    }
    targets = {standard for _, standard in _alias_rows(APPLIED)}
    unknown = targets - known
    assert not unknown, f"alias targets not in reference tables: {sorted(unknown)}"


def test_multi_target_aliases_have_all_candidates_in_file():
    rows = _alias_rows(APPLIED)
    grouped: dict[str, set[str]] = {}
    for alias, standard in rows:
        grouped.setdefault(normalize(alias), set()).add(standard)
    # The documented ambiguous abbreviations must map to several targets,
    # never silently to one.
    for abbreviation, expected_count in (("CMU", 2), ("USC", 2), ("OSU", 3), ("UW", 2)):
        assert len(grouped[normalize(abbreviation)]) == expected_count, abbreviation


def test_undergrad_alias_file_covers_mainland_abbreviations():
    keys = {normalize(alias) for alias, _ in _alias_rows(UNDERGRAD)}
    for abbreviation in ("ZJU", "BUPT", "复旦", "浙大", "BUAA", "北邮", "中科大"):
        assert normalize(abbreviation) in keys, abbreviation


def test_undergrad_alias_targets_exist_in_reference_set(db):
    refs = load_resolver(db)
    known = {ref.standard_name for ref in refs._refs[UNDERGRAD]}
    targets = {standard for _, standard in _alias_rows(UNDERGRAD)}
    unknown = targets - known
    assert not unknown, f"undergrad alias targets not in soft rank: {sorted(unknown)}"
