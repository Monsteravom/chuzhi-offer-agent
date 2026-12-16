"""Resolve raw school names to standard names (L1 exact + L2 normalized).

Public seam: `SchoolResolver.resolve(raw_name, entity_type)` returns a
`Resolution`; `load_resolver(conn)` builds a resolver from the reference
tables in the database.
"""

from __future__ import annotations

from dataclasses import dataclass

import psycopg
from psycopg.rows import dict_row
from rapidfuzz import process as fuzz_process
from rapidfuzz import fuzz

from data_backend.matching import policy
from data_backend.matching.aliases import ALIAS_FILES, load_alias_table
from data_backend.matching.entities import (
    APPLIED,
    ENTITY_TYPES,
    UNDERGRAD,
)
from data_backend.matching.normalize import normalize

__all__ = [
    "APPLIED",
    "UNDERGRAD",
    "ENTITY_TYPES",
    "Reference",
    "MatchCandidate",
    "Resolution",
    "SchoolResolver",
    "load_resolver",
]

APPLIED = "applied_school"
UNDERGRAD = "undergraduate_school"
ENTITY_TYPES = (APPLIED, UNDERGRAD)

METHOD_EXACT = "exact"
METHOD_NORMALIZED = "normalized"
METHOD_ALIAS = "alias"
METHOD_FUZZY = "fuzzy"
METHOD_UNMATCHED = "unmatched"


@dataclass(frozen=True)
class Reference:
    """One standard school and the raw spellings that resolve to it."""

    standard_name: str
    rank_band: str | None          # applied: Top band; undergrad: 软科层次
    rank_text: str | None          # undergrad only: 软科排名区间
    exact_names: tuple[str, ...]
    normalized_names: tuple[str, ...]


@dataclass(frozen=True)
class MatchCandidate:
    standard_name: str
    score: float | None


@dataclass(frozen=True)
class Resolution:
    raw_name: str
    entity_type: str
    standard_name: str | None
    rank_band: str | None
    rank_text: str | None
    match_method: str
    confidence: float | None
    needs_review: bool
    candidates: tuple[MatchCandidate, ...]


class SchoolResolver:
    def __init__(
        self,
        applied: list[Reference],
        undergrad: list[Reference],
        aliases: dict[str, dict[str, set[str]]] | None = None,
    ):
        self._refs: dict[str, list[Reference]] = {
            APPLIED: applied,
            UNDERGRAD: undergrad,
        }
        self._exact: dict[str, dict[str, dict[str, Reference]]] = {
            entity: {} for entity in ENTITY_TYPES
        }
        self._normalized: dict[str, dict[str, dict[str, Reference]]] = {
            entity: {} for entity in ENTITY_TYPES
        }
        self._aliases: dict[str, dict[str, dict[str, Reference]]] = {
            entity: {} for entity in ENTITY_TYPES
        }
        for entity, refs in self._refs.items():
            for ref in refs:
                for name in ref.exact_names:
                    # Index by name -> {standard_name: ref}: reference data can
                    # give two schools the same English name (ADR-0001: never
                    # silently pick one).
                    self._exact[entity].setdefault(name, {})[ref.standard_name] = ref
                for key in ref.normalized_names:
                    self._normalized[entity].setdefault(key, {})[
                        ref.standard_name
                    ] = ref
        for entity, table in (aliases or {}).items():
            for key, standards in table.items():
                resolved = {}
                for standard in standards:
                    ref = self._by_standard(entity, standard)
                    if ref is None:
                        raise ValueError(
                            f"alias {key!r} targets unknown standard name "
                            f"{standard!r} for {entity}"
                        )
                    resolved[standard] = ref
                self._aliases[entity][key] = resolved

    def _by_standard(self, entity_type: str, standard_name: str) -> Reference | None:
        for ref in self._refs[entity_type]:
            if ref.standard_name == standard_name:
                return ref
        return None

    def _resolved(
        self, raw_name: str, entity_type: str, ref: Reference,
        method: str, confidence: float,
    ) -> Resolution:
        return Resolution(
            raw_name=raw_name,
            entity_type=entity_type,
            standard_name=ref.standard_name,
            rank_band=ref.rank_band,
            rank_text=ref.rank_text,
            match_method=method,
            confidence=confidence,
            needs_review=False,
            candidates=(),
        )

    def _ambiguous(
        self, raw_name: str, entity_type: str,
        hits: dict[str, Reference], method: str,
    ) -> Resolution:
        return Resolution(
            raw_name=raw_name,
            entity_type=entity_type,
            standard_name=None,
            rank_band=None,
            rank_text=None,
            match_method=method,
            confidence=None,
            needs_review=True,
            candidates=tuple(
                MatchCandidate(standard_name=name, score=None)
                for name in sorted(hits)
            ),
        )

    def _fuzzy(self, raw_name: str, entity_type: str, stripped: str) -> Resolution | None:
        """L4 fuzzy match within this entity's reference set, or None to fall through."""
        folded = normalize(stripped)
        if len(folded) < policy.FUZZY_MIN_CHARS:
            return None

        # Fold every standard name, match against the folded list, and map
        # hits back to standards by index (rapidfuzz returns values, not keys).
        standards = [ref.standard_name for ref in self._refs[entity_type]]
        folded_standards = [normalize(standard) for standard in standards]
        hits = fuzz_process.extract(folded, folded_standards, scorer=fuzz.WRatio, limit=2)
        best_index, best_raw = hits[0][2], hits[0][1]
        best_score = round(best_raw / 100, 3)
        runner_up = round(hits[1][1] / 100, 3) if len(hits) > 1 else 0.0
        margin = best_score - runner_up

        if best_score >= policy.FUZZY_AUTO_PASS and margin >= policy.FUZZY_MIN_MARGIN:
            ref = self._by_standard(entity_type, standards[best_index])
            if ref is not None:
                return self._resolved(
                    raw_name, entity_type, ref, METHOD_FUZZY, best_score
                )

        if best_score >= policy.FUZZY_REVIEW_FLOOR:
            return Resolution(
                raw_name=raw_name,
                entity_type=entity_type,
                standard_name=None,
                rank_band=None,
                rank_text=None,
                match_method=METHOD_FUZZY,
                confidence=None,
                needs_review=True,
                candidates=tuple(
                    MatchCandidate(
                        standard_name=standards[index], score=round(score / 100, 3)
                    )
                    for _, score, index in hits
                ),
            )
        return None

    def resolve(self, raw_name: str, entity_type: str) -> Resolution:
        if entity_type not in ENTITY_TYPES:
            raise ValueError(f"unknown entity_type: {entity_type!r}")

        stripped = raw_name.strip()
        exact_hits = self._exact[entity_type].get(stripped, {})
        if len(exact_hits) == 1:
            return self._resolved(
                raw_name, entity_type, next(iter(exact_hits.values())),
                METHOD_EXACT, policy.CONFIDENCE_EXACT,
            )
        if len(exact_hits) > 1:
            return self._ambiguous(raw_name, entity_type, exact_hits, METHOD_EXACT)

        normalized_hits = self._normalized[entity_type].get(normalize(stripped), {})
        if len(normalized_hits) == 1:
            return self._resolved(
                raw_name, entity_type, next(iter(normalized_hits.values())),
                METHOD_NORMALIZED, policy.CONFIDENCE_NORMALIZED,
            )
        if len(normalized_hits) > 1:
            return self._ambiguous(
                raw_name, entity_type, normalized_hits, METHOD_NORMALIZED
            )

        alias_hits = self._aliases[entity_type].get(normalize(stripped), {})
        if len(alias_hits) == 1:
            return self._resolved(
                raw_name, entity_type, next(iter(alias_hits.values())),
                METHOD_ALIAS, policy.CONFIDENCE_ALIAS,
            )
        if len(alias_hits) > 1:
            return self._ambiguous(raw_name, entity_type, alias_hits, METHOD_ALIAS)

        fuzzy = self._fuzzy(raw_name, entity_type, stripped)
        if fuzzy is not None:
            return fuzzy

        return Resolution(
            raw_name=raw_name,
            entity_type=entity_type,
            standard_name=None,
            rank_band=None,
            rank_text=None,
            match_method=METHOD_UNMATCHED,
            confidence=None,
            needs_review=False,
            candidates=(),
        )


def load_resolver(conn: psycopg.Connection) -> SchoolResolver:
    applied = [
        Reference(
            standard_name=row["standard_name"],
            rank_band=row["rank_band"],
            rank_text=None,
            exact_names=(row["standard_name"],),
            normalized_names=(normalize(row["standard_name"]),),
        )
        for row in conn.execute(
            "SELECT standard_name, rank_band FROM school_rank ORDER BY standard_name"
        ).fetchall()
    ]
    undergrad = [
        Reference(
            standard_name=row["standard_name"],
            rank_band=row["tier"] or None,
            rank_text=row["rank_text"] or None,
            exact_names=(
                (row["standard_name"], row["english_name"])
                if row["english_name"]
                else (row["standard_name"],)
            ),
            normalized_names=(
                (normalize(row["standard_name"]), normalize(row["english_name"]))
                if row["english_name"]
                else (normalize(row["standard_name"]),)
            ),
        )
        for row in conn.execute(
            "SELECT standard_name, rank_text, english_name, tier FROM soft_rank "
            "ORDER BY standard_name"
        ).fetchall()
    ]
    return SchoolResolver(
        applied=applied,
        undergrad=undergrad,
        aliases={
            entity: load_alias_table(entity)
            for entity in ENTITY_TYPES
            if ALIAS_FILES.get(entity) is not None
        },
    )
