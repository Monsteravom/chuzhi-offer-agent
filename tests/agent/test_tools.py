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


def test_timeout_produces_retryable_error(db):
    import time

    from agent.tools import run_with_timeout

    def slow_tool(conn, **kwargs):
        time.sleep(2)

    with pytest.raises(TimeoutError):
        run_with_timeout(slow_tool, db, timeout_seconds=0.1)


def test_unknown_tool_gets_its_own_error_code(db):
    result = call_tool(db, "drop_tables", {})
    assert result["ok"] is False
    assert result["error_code"] == "UNKNOWN_TOOL"
    assert result["retryable"] is False
