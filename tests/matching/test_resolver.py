"""Seam tests for the school-name resolver's public return value."""

from __future__ import annotations

import pytest

from data_backend.matching.resolver import APPLIED, UNDERGRAD

pytestmark = pytest.mark.integration


def test_exact_applied_hit(resolver):
    resolution = resolver.resolve("Carnegie Mellon University", APPLIED)

    assert resolution.standard_name == "Carnegie Mellon University"
    assert resolution.rank_band == "Top 21-30"
    assert resolution.match_method == "exact"
    assert resolution.confidence == 1.0
    assert resolution.needs_review is False
    assert resolution.candidates == ()


def test_normalized_applied_hit_absorbs_case_and_punctuation(resolver):
    resolution = resolver.resolve("UNIVERSITY OF WISCONSIN-MADISON", APPLIED)

    assert resolution.standard_name == "University of Wisconsin--Madison"
    assert resolution.match_method == "normalized"
    assert resolution.confidence == 0.95
    assert resolution.needs_review is False


def test_exact_hit_survives_surrounding_whitespace(resolver):
    resolution = resolver.resolve("Carnegie Mellon University  ", APPLIED)

    assert resolution.match_method == "exact"
    assert resolution.standard_name == "Carnegie Mellon University"


def test_non_school_input_is_unmatched_not_review(resolver):
    resolution = resolver.resolve("北京211", APPLIED)

    assert resolution.standard_name is None
    assert resolution.match_method == "unmatched"
    assert resolution.confidence is None
    assert resolution.needs_review is False
    assert resolution.candidates == ()


def test_undergrad_normalized_hit_via_english_name(resolver):
    resolution = resolver.resolve("SHANTOU UNIVERSITY", UNDERGRAD)

    assert resolution.standard_name == "汕头大学"
    assert resolution.rank_band is None          # 软科层次 empty for this school
    assert resolution.rank_text == "166"
    assert resolution.match_method == "normalized"
    assert resolution.confidence == 0.95


def test_ambiguous_normalized_name_goes_to_review(resolver):
    # Real reference collision: 台州学院 and 泰州学院 both normalize
    # to the same English name key (taizhouuniversity).
    resolution = resolver.resolve("Taizhou University", UNDERGRAD)

    assert resolution.standard_name is None
    assert resolution.needs_review is True
    assert resolution.confidence is None
    candidate_names = {c.standard_name for c in resolution.candidates}
    assert candidate_names == {"台州学院", "泰州学院"}
    assert all(c.score is None for c in resolution.candidates)


def test_alias_single_target_hit(resolver):
    resolution = resolver.resolve("NEU", APPLIED)

    assert resolution.standard_name == "Northeastern University"
    assert resolution.match_method == "alias"
    assert resolution.confidence == 0.90
    assert resolution.needs_review is False


def test_alias_matches_case_insensitively_and_handles_campus_variants(resolver):
    assert resolver.resolve("哥大", APPLIED).standard_name == "Columbia University"
    assert resolver.resolve("NYU.TANDON", APPLIED).standard_name == "New York University"
    assert (
        resolver.resolve("UW-Madison", APPLIED).standard_name
        == "University of Wisconsin--Madison"
    )


def test_multi_target_alias_goes_to_review(resolver):
    resolution = resolver.resolve("CMU", APPLIED)

    assert resolution.standard_name is None
    assert resolution.match_method == "alias"
    assert resolution.needs_review is True
    assert {c.standard_name for c in resolution.candidates} == {
        "Carnegie Mellon University",
        "Central Michigan University",
    }


def test_three_way_alias_goes_to_review_with_all_candidates(resolver):
    resolution = resolver.resolve("OSU", APPLIED)

    assert resolution.needs_review is True
    assert {c.standard_name for c in resolution.candidates} == {
        "The Ohio State University",
        "Oklahoma State University",
        "Oregon State University",
    }


def test_undergrad_alias_hit_carries_soft_rank_tier(resolver):
    resolution = resolver.resolve("ZJU", UNDERGRAD)

    assert resolution.standard_name == "浙江大学"
    assert resolution.match_method == "alias"
    assert resolution.confidence == 0.90
    assert resolution.rank_band == "双一流/985/211"
    assert resolution.rank_text == "3"


def test_undergrad_aliases_hit_chinese_short_names(resolver):
    assert resolver.resolve("浙大", UNDERGRAD).standard_name == "浙江大学"
    assert resolver.resolve("复旦", UNDERGRAD).standard_name == "复旦大学"
    assert resolver.resolve("BUAA", UNDERGRAD).standard_name == "北京航空航天大学"
    assert resolver.resolve("北邮", UNDERGRAD).standard_name == "北京邮电大学"


def test_cross_entity_aliases_do_not_leak(resolver):
    # UCSD is an applied-school alias; as an undergrad school it means the
    # applicant studied in the US — soft rank has no such row, so it must
    # stay unmatched rather than resolve to anything.
    applied = resolver.resolve("UCSD", APPLIED)
    undergrad = resolver.resolve("UCSD", UNDERGRAD)
    assert applied.standard_name == "University of California, San Diego"
    assert undergrad.match_method == "unmatched"


def test_ambiguous_undergrad_abbreviation_jiaoda_goes_to_review(resolver):
    resolution = resolver.resolve("交大", UNDERGRAD)

    assert resolution.needs_review is True
    assert {c.standard_name for c in resolution.candidates} == {
        "上海交通大学",
        "西安交通大学",
        "北京交通大学",
    }


def test_fuzzy_typo_with_clear_margin_auto_passes(resolver):
    resolution = resolver.resolve("Univerisity of Washington", APPLIED)

    assert resolution.standard_name == "University of Washington"
    assert resolution.match_method == "fuzzy"
    assert resolution.confidence is not None and resolution.confidence >= 0.95
    assert resolution.needs_review is False


def test_fuzzy_middling_score_goes_to_review_with_scored_candidates(resolver):
    # Real trap: unqualified 'University of Michigan' fuzzy-matches the
    # Flint campus first. It must go to review, never auto-pick a campus.
    resolution = resolver.resolve("University of Michigan", APPLIED)

    assert resolution.standard_name is None
    assert resolution.match_method == "fuzzy"
    assert resolution.needs_review is True
    assert resolution.candidates
    assert all(c.score is not None for c in resolution.candidates)
    best = max(resolution.candidates, key=lambda c: c.score)
    assert best.score >= 0.80


def test_short_abbreviation_never_enters_fuzzy(resolver):
    # MSU is a real-world abbreviation for an in-reference school, but
    # 3-character inputs must not fuzzy-match: too much misfire risk.
    resolution = resolver.resolve("MSU", APPLIED)

    assert resolution.match_method == "unmatched"
    assert resolution.needs_review is False
    assert resolution.candidates == ()


def test_fuzzy_low_score_stays_unmatched(resolver):
    resolution = resolver.resolve("SOME RANDOM TEXT SCHOOL", APPLIED)

    assert resolution.match_method == "unmatched"
    assert resolution.standard_name is None
    assert resolution.needs_review is False
