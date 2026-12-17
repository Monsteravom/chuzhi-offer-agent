"""Read-only agent tools with a uniform envelope contract.

Contract (see agent/tool_contract.md):
    success -> {ok: True, data: <tool payload>}
    failure -> {ok: False, error_code, message, retryable}

Every tool validates its own arguments (INVALID_PARAM), runs under a hard
timeout (TOOL_TIMEOUT, retryable), and never mutates the database (ADR-0002).
"""

from __future__ import annotations

import concurrent.futures
import time
from dataclasses import asdict
from typing import Any, Callable

import psycopg

from data_backend.matching.resolver import APPLIED, UNDERGRAD, load_resolver
from db.seed import APPLICATION_COLUMNS

INVALID_PARAM = "INVALID_PARAM"
TOOL_TIMEOUT = "TOOL_TIMEOUT"
UNKNOWN_TOOL = "UNKNOWN_TOOL"
DB_ERROR = "DB_ERROR"

TOOL_ROW_LIMIT = 50
TOOL_DEFAULT_LIMIT = 10
TOOL_TIMEOUT_SECONDS = 5.0

FILTER_FIELDS = ("school", "major", "degree", "admission_year", "admission_semester", "application_result")
RESULT_VALUES = ("AD无奖", "AD小奖", "Offer", "Reject", "Waiting")
SEMESTER_VALUES = ("Fall", "Spring", "Summer")

SEARCH_COLUMNS = (
    "id",
    "application_result",
    "admission_year",
    "admission_semester",
    "degree",
    "major",
    "school_name",
    "school_standard_name",
    "school_rank_band",
    "undergraduate_school_name",
    "undergrad_standard_name",
    "undergrad_tier",
    "specific_program_name",
)

# name -> (description, json-schema-ish spec, function)
TOOLS: dict[str, dict[str, Any]] = {}


def tool(name: str, description: str, schema: dict) -> Callable:
    def register(func: Callable) -> Callable:
        TOOLS[name] = {
            "description": description,
            "schema": schema,
            "func": func,
        }
        return func

    return register


def envelope_ok(data: Any) -> dict:
    return {"ok": True, "data": data, "error_code": None, "message": None, "retryable": False}


def envelope_err(error_code: str, message: str, retryable: bool = False) -> dict:
    return {"ok": False, "data": None, "error_code": error_code, "message": message, "retryable": retryable}


def run_with_timeout(
    func: Callable, conn: psycopg.Connection, *, timeout_seconds: float, **kwargs
) -> Any:
    """Run a tool body with a hard timeout; cancel the query on expiry."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(func, conn, **kwargs)
        try:
            return future.result(timeout=timeout_seconds)
        except concurrent.futures.TimeoutError:
            conn.cancel()  # unblock the worker so the pool shuts down cleanly
            raise


def call_tool(conn: psycopg.Connection, name: str, args: dict) -> dict:
    entry = TOOLS.get(name)
    if entry is None:
        return envelope_err(UNKNOWN_TOOL, f"unknown tool: {name!r}")

    args = dict(args or {})
    for required in entry["schema"].get("required", []):
        if required not in args:
            return envelope_err(INVALID_PARAM, f"missing required argument: {required!r}")

    started = time.monotonic()
    try:
        data = run_with_timeout(
            entry["func"], conn, timeout_seconds=TOOL_TIMEOUT_SECONDS, **args
        )
    except ToolArgError as error:
        return envelope_err(INVALID_PARAM, str(error))
    except TimeoutError:
        # run_with_timeout raises TimeoutError (via future.result) after
        # conn.cancel(); surface it as the documented retryable envelope
        # instead of letting the exception escape call_tool.
        return envelope_err(TOOL_TIMEOUT, "tool timed out", retryable=True)
    except psycopg.errors.QueryCanceled:
        return envelope_err(TOOL_TIMEOUT, "tool timed out", retryable=True)
    except psycopg.Error as error:
        return envelope_err(DB_ERROR, f"database error: {error}", retryable=True)
    return envelope_ok(data)


class ToolArgError(ValueError):
    """Raised by tools on invalid arguments; surfaced as INVALID_PARAM."""


def _validated_filters(filters: dict | None) -> dict[str, str]:
    if filters is None:
        return {}
    if not isinstance(filters, dict):
        raise ToolArgError("filters must be an object")
    cleaned: dict[str, str] = {}
    for key, value in filters.items():
        if key not in FILTER_FIELDS:
            raise ToolArgError(f"unknown filter field: {key!r}")
        if not isinstance(value, str) or not (1 <= len(value) <= 100):
            raise ToolArgError(f"filter {key!r} must be a string of 1-100 chars")
        cleaned[key] = value
    return cleaned


def _validated_paging(limit: Any, offset: Any) -> tuple[int, int]:
    if isinstance(limit, bool) or not isinstance(limit, int) or not (1 <= limit <= TOOL_ROW_LIMIT):
        raise ToolArgError(f"limit must be an integer in [1, {TOOL_ROW_LIMIT}]")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ToolArgError("offset must be a non-negative integer")
    return limit, offset


@tool(
    "resolve_school_name",
    "Resolve a raw school name to its standard name, tier and match quality.",
    {
        "type": "object",
        "properties": {
            "raw_name": {"type": "string", "minLength": 1},
            "entity_type": {"enum": [APPLIED, UNDERGRAD]},
        },
        "required": ["raw_name"],
    },
)
def resolve_school_name(conn: psycopg.Connection, raw_name: str, entity_type: str = APPLIED) -> dict:
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise ToolArgError("raw_name must be a non-empty string")
    if entity_type not in (APPLIED, UNDERGRAD):
        raise ToolArgError(f"entity_type must be one of {APPLIED}, {UNDERGRAD}")

    resolver = load_resolver(conn)
    return asdict(resolver.resolve(raw_name.strip(), entity_type))


@tool(
    "search_offers",
    "Search application records; filters on school/major/degree/year/result.",
    {
        "type": "object",
        "properties": {
            "filters": {
                "type": "object",
                "properties": {field: {"type": "string"} for field in FILTER_FIELDS},
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": TOOL_ROW_LIMIT},
            "offset": {"type": "integer", "minimum": 0},
        },
    },
)
def search_offers(
    conn: psycopg.Connection,
    filters: dict | None = None,
    limit: int = TOOL_DEFAULT_LIMIT,
    offset: int = 0,
) -> dict:
    limit, offset = _validated_paging(limit, offset)
    cleaned = _validated_filters(filters)
    where, params = _build_where(cleaned)

    columns = ", ".join(SEARCH_COLUMNS)
    total = conn.execute(
        f"SELECT count(*) AS n FROM v_applications_enriched {where}", params
    ).fetchone()["n"]
    rows = conn.execute(
        f"SELECT {columns} FROM v_applications_enriched {where} "
        f"ORDER BY id LIMIT %s OFFSET %s",
        [*params, limit, offset],
    ).fetchall()

    return {
        "rows": rows,
        "total": total,
        "limit": limit,
        "offset": offset,
        "truncated": total > offset + limit,
    }


GROUP_FIELDS = ("school", "major", "degree", "admission_year", "admission_semester")
GROUP_SQL_COLUMN = {
    "school": "COALESCE(school_standard_name, school_name)",
    "major": "major",
    "degree": "degree",
    "admission_year": "admission_year",
    "admission_semester": "admission_semester",
}
STATS_MAX_GROUPS = 50


def _build_where(cleaned: dict[str, str]) -> tuple[str, list[str]]:
    clauses: list[str] = []
    params: list[str] = []
    if "school" in cleaned:
        # Match raw spelling or the resolved standard name.
        clauses.append("(school_name = %s OR school_standard_name = %s)")
        params += [cleaned["school"], cleaned["school"]]
    for field in ("major", "degree", "admission_year", "admission_semester", "application_result"):
        if field in cleaned:
            clauses.append(f"{field} = %s")
            params.append(cleaned[field])
    if "application_result" in cleaned and cleaned["application_result"] not in RESULT_VALUES:
        raise ToolArgError(
            f"application_result must be one of: {', '.join(RESULT_VALUES)}"
        )
    if "admission_semester" in cleaned and cleaned["admission_semester"] not in SEMESTER_VALUES:
        raise ToolArgError(
            f"admission_semester must be one of: {', '.join(SEMESTER_VALUES)}"
        )
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where, params


@tool(
    "offer_stats",
    "Aggregate applications by a dimension: counts per result and admit rate "
    "(Waiting is reported separately and excluded from the rate denominator).",
    {
        "type": "object",
        "properties": {
            "group_by": {"enum": list(GROUP_FIELDS)},
            "filters": {
                "type": "object",
                "properties": {field: {"type": "string"} for field in FILTER_FIELDS},
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": STATS_MAX_GROUPS},
        },
        "required": ["group_by"],
    },
)
def offer_stats(
    conn: psycopg.Connection,
    group_by: str,
    filters: dict | None = None,
    limit: int = 20,
) -> dict:
    if group_by not in GROUP_FIELDS:
        raise ToolArgError(f"group_by must be one of: {', '.join(GROUP_FIELDS)}")
    if isinstance(limit, bool) or not isinstance(limit, int) or not (1 <= limit <= STATS_MAX_GROUPS):
        raise ToolArgError(f"limit must be an integer in [1, {STATS_MAX_GROUPS}]")
    cleaned = _validated_filters(filters)
    where, params = _build_where(cleaned)
    column = GROUP_SQL_COLUMN[group_by]

    rows = conn.execute(
        f"""
        SELECT {column} AS grp,
               count(*) AS applications,
               count(*) FILTER (WHERE application_result = 'Offer') AS offers,
               count(*) FILTER (WHERE application_result IN ('AD无奖', 'AD小奖')) AS admissions,
               count(*) FILTER (WHERE application_result = 'Reject') AS rejects,
               count(*) FILTER (WHERE application_result = 'Waiting') AS waiting
        FROM v_applications_enriched {where}
        GROUP BY {column}
        ORDER BY applications DESC, grp
        LIMIT %s
        """,
        [*params, limit],
    ).fetchall()

    groups = []
    for row in rows:
        denominator = row["applications"] - row["waiting"]
        rate = (
            (row["offers"] + row["admissions"]) / denominator
            if denominator > 0 else None
        )
        groups.append({
            "group": row["grp"],
            "applications": row["applications"],
            "offers": row["offers"],
            "admissions": row["admissions"],
            "rejects": row["rejects"],
            "waiting": row["waiting"],
            "admit_rate": rate,
        })
    return {
        "group_by": group_by,
        "groups": groups,
        "rate_note": "admit_rate = (Offer + AD) / (applications - Waiting)",
    }


@tool(
    "get_application_detail",
    "Fetch one application record with both sides of school-name matching.",
    {"type": "object", "properties": {"id": {"type": "integer", "minimum": 1}}, "required": ["id"]},
)
def get_application_detail(conn: psycopg.Connection, id: int) -> dict:
    if isinstance(id, bool) or not isinstance(id, int) or id < 1:
        raise ToolArgError("id must be a positive integer")

    row = conn.execute(
        "SELECT * FROM v_applications_enriched WHERE id = %s", (id,)
    ).fetchone()
    if row is None:
        return {"found": False, "record": None, "school_match": None, "undergrad_match": None}

    record = {column: row[column] for column in APPLICATION_COLUMNS}
    school_match = {
        "standard_name": row["school_standard_name"],
        "rank_band": row["school_rank_band"],
        "match_method": row["school_match_method"],
        "confidence": row["school_match_confidence"],
        "needs_review": row["school_needs_review"],
    }
    undergrad_match = {
        "standard_name": row["undergrad_standard_name"],
        "rank_text": row["undergrad_rank_text"],
        "tier": row["undergrad_tier"],
        "match_method": row["undergrad_match_method"],
        "confidence": row["undergrad_match_confidence"],
        "needs_review": row["undergrad_needs_review"],
    }
    return {
        "found": True,
        "record": record,
        "school_match": school_match,
        "undergrad_match": undergrad_match,
    }
