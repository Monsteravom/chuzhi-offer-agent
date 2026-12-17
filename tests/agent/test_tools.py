"""Contract tests for the read-only agent tools."""

from __future__ import annotations

import pytest

from agent.tools import (
    INVALID_PARAM,
    TOOL_TIMEOUT,
    call_tool,
    resolve_school_name,
    search_offers,
)

pytestmark = pytest.mark.integration


def test_resolve_tool_returns_envelope_with_resolution(db):
    result = call_tool(db, "resolve_school_name", {"raw_name": "NEU"})

    assert result["ok"] is True
    assert result["error_code"] is None
    data = result["data"]
    assert data["standard_name"] == "Northeastern University"
    assert data["match_method"] == "alias"
    assert data["confidence"] == 0.90
    assert data["rank_band"] == "Top 51-100"


def test_resolve_tool_rejects_bad_params(db):
    for args in (
        {"raw_name": ""},
        {"raw_name": "NEU", "entity_type": "banana"},
        {},
    ):
        result = call_tool(db, "resolve_school_name", args)
        assert result["ok"] is False
        assert result["error_code"] == INVALID_PARAM
        assert result["retryable"] is False


def test_search_tool_rejects_bad_params(db):
    for args in (
        {"limit": 51},
        {"limit": 0},
        {"offset": -1},
        {"filters": {"banana": "x"}},
        {"filters": {"school": "x" * 200}},
        {"limit": "ten"},
    ):
        result = call_tool(db, "search_offers", args)
        assert result["ok"] is False, args
        assert result["error_code"] == INVALID_PARAM
        assert result["retryable"] is False


def test_search_tool_returns_rows_and_total(db):
    result = call_tool(
        db,
        "search_offers",
        {"filters": {"school": "Northeastern University"}, "limit": 10, "offset": 0},
    )

    assert result["ok"] is True
    data = result["data"]
    assert data["total"] == len(data["rows"]) or data["truncated"] is True
    assert data["rows"]
    row = data["rows"][0]
    assert "id" in row and "application_result" in row


def test_search_tool_truncates_with_marker(db):
    result = call_tool(
        db, "search_offers", {"filters": {"school": "CMU"}, "limit": 5, "offset": 0}
    )

    data = result["data"]
    assert data["total"] > 5          # CMU has hundreds of records
    assert len(data["rows"]) == 5
    assert data["truncated"] is True


def test_search_tool_empty_result_is_success_not_error(db):
    result = call_tool(
        db, "search_offers", {"filters": {"school": "No Such School Anywhere"}}
    )

    assert result["ok"] is True
    assert result["data"]["rows"] == []
    assert result["data"]["total"] == 0
    assert result["data"]["truncated"] is False


def test_timeout_produces_retryable_error(db, monkeypatch):
    import time

    import agent.tools as tools_module

    def slow_tool(conn, **kwargs):
        time.sleep(0.2)

    tools_module.TOOLS["slow_tool"] = {
        "description": "slow test tool",
        "schema": {},
        "func": slow_tool,
    }
    monkeypatch.setattr(tools_module, "TOOL_TIMEOUT_SECONDS", 0.05)
    try:
        result = tools_module.call_tool(db, "slow_tool", {})
        assert result["ok"] is False
        assert result["error_code"] == TOOL_TIMEOUT
        assert result["retryable"] is True
    finally:
        del tools_module.TOOLS["slow_tool"]


def test_unknown_tool_gets_its_own_error_code(db):
    result = call_tool(db, "drop_tables", {})
    assert result["ok"] is False
    assert result["error_code"] == "UNKNOWN_TOOL"
    assert result["retryable"] is False


def test_offer_stats_rejects_bad_group_by(db):
    for args in ({"group_by": "banana"}, {}, {"group_by": "school; DROP TABLE x"}):
        result = call_tool(db, "offer_stats", args)
        assert result["ok"] is False, args
        assert result["error_code"] == INVALID_PARAM


def test_offer_stats_matches_handwritten_sql(db):
    result = call_tool(
        db, "offer_stats", {"group_by": "admission_year", "filters": {"school": "NEU"}}
    )
    assert result["ok"] is True

    sql_rows = db.execute(
        """
        SELECT admission_year AS grp,
               count(*) AS applications,
               count(*) FILTER (WHERE application_result = 'Offer') AS offers,
               count(*) FILTER (WHERE application_result IN ('AD无奖','AD小奖')) AS ads,
               count(*) FILTER (WHERE application_result = 'Reject') AS rejects,
               count(*) FILTER (WHERE application_result = 'Waiting') AS waiting
        FROM v_applications_enriched
        WHERE school_name = 'NEU' OR school_standard_name = 'NEU'
        GROUP BY admission_year ORDER BY admission_year
        """
    ).fetchall()

    by_year = {row["group"]: row for row in result["data"]["groups"]}
    assert len(by_year) == len(sql_rows)
    for sql_row in sql_rows:
        tool_row = by_year[sql_row["grp"]]
        assert tool_row["applications"] == sql_row["applications"]
        assert tool_row["offers"] == sql_row["offers"]
        assert tool_row["admissions"] == sql_row["ads"]
        assert tool_row["rejects"] == sql_row["rejects"]
        assert tool_row["waiting"] == sql_row["waiting"]


def test_offer_stats_excludes_waiting_from_default_rate(db):
    result = call_tool(
        db, "offer_stats", {"group_by": "school", "filters": {"school": "NEU"}}
    )
    row = result["data"]["groups"][0]

    expected_rate = (row["offers"] + row["admissions"]) / (
        row["applications"] - row["waiting"]
    )
    assert row["admit_rate"] == pytest.approx(expected_rate)
    # And the row does carry the waiting count separately.
    assert row["waiting"] > 0


def test_offer_stats_empty_group_set_is_success(db):
    result = call_tool(
        db, "offer_stats", {"group_by": "school", "filters": {"school": "不存在学校"}}
    )
    assert result["ok"] is True
    assert result["data"]["groups"] == []


def test_detail_returns_record_and_both_match_sides(db):
    found = db.execute(
        "SELECT id FROM applications WHERE school_name = 'NEU' LIMIT 1"
    ).fetchone()
    result = call_tool(db, "get_application_detail", {"id": found["id"]})

    assert result["ok"] is True
    data = result["data"]
    assert data["found"] is True
    record = data["record"]
    for column in ("id", "application_result", "school_name", "t_individual_total", "additional_background_info"):
        assert column in record
    assert record["id"] == found["id"]
    assert data["school_match"]["standard_name"] == "Northeastern University"
    assert "undergrad_match" in data


def test_detail_reports_unresolved_school_honestly(db):
    # CMU sits in the review queue (two alias candidates), so its detail
    # must show needs_review, never a silently picked standard name.
    found = db.execute(
        "SELECT id FROM applications WHERE school_name = 'CMU' LIMIT 1"
    ).fetchone()
    result = call_tool(db, "get_application_detail", {"id": found["id"]})

    school_match = result["data"]["school_match"]
    assert school_match["standard_name"] is None
    assert school_match["needs_review"] is True


def test_detail_not_found_is_success_with_found_false(db):
    result = call_tool(db, "get_application_detail", {"id": 999999999})
    assert result["ok"] is True
    assert result["data"]["found"] is False


def test_detail_rejects_bad_ids(db):
    for args in ({"id": "abc"}, {"id": -1}, {"id": 0}, {}):
        result = call_tool(db, "get_application_detail", args)
        assert result["ok"] is False, args
        assert result["error_code"] == INVALID_PARAM


def test_search_paging_returns_disjoint_pages(db):
    first = call_tool(
        db, "search_offers", {"filters": {"school": "CMU"}, "limit": 5, "offset": 0}
    )["data"]
    second = call_tool(
        db, "search_offers", {"filters": {"school": "CMU"}, "limit": 5, "offset": 5}
    )["data"]

    first_ids = {r["id"] for r in first["rows"]}
    second_ids = {r["id"] for r in second["rows"]}
    assert first_ids and second_ids
    assert not first_ids & second_ids
    assert first["truncated"] is True
    assert second["truncated"] is True


def test_database_error_returns_retryable_envelope(db, monkeypatch):
    import psycopg

    def broken(conn, **kwargs):
        raise psycopg.errors.ConnectionException("connection reset")

    from agent.tools import TOOLS

    TOOLS["boom"] = {"description": "broken", "schema": {}, "func": broken}
    try:
        result = call_tool(db, "boom", {})
        assert result["ok"] is False
        assert result["error_code"] == "DB_ERROR"
        assert result["retryable"] is True
    finally:
        del TOOLS["boom"]
