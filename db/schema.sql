-- 留学申请数据 / Agent 工具 schema（PostgreSQL 16）
-- 原始值一律以 TEXT 保存，规范化只发生在 school_mapping 与视图层。

CREATE TABLE IF NOT EXISTS applications (
    id                          BIGINT PRIMARY KEY,
    application_result          TEXT NOT NULL,
    admission_year              TEXT,
    admission_semester          TEXT,
    degree                      TEXT,
    major                       TEXT,
    school_name                 TEXT,
    result_school_country       TEXT,
    undergraduate_school_rank   TEXT,
    undergraduate_school_name   TEXT,
    undergraduate_major         TEXT,
    undergraduate_gpa_rank      TEXT,
    graduate_school_name        TEXT,
    graduate_major              TEXT,
    graduate_gpa_rank           TEXT,
    graduate_school_rank        TEXT,
    specific_program_name       TEXT,
    t_individual_total          TEXT,
    g_individual_total          TEXT,
    additional_background_info  TEXT,
    CONSTRAINT applications_result_domain CHECK (
        application_result IN ('AD无奖', 'AD小奖', 'Offer', 'Reject', 'Waiting')
    )
);

COMMENT ON TABLE applications IS '申请记录原始表：20 个字段按源 JSON 原样保存，不做清洗改写。';
COMMENT ON COLUMN applications.application_result IS '申请结果：AD无奖 / AD小奖 / Offer / Reject / Waiting。';

CREATE INDEX IF NOT EXISTS idx_applications_school ON applications (school_name);
CREATE INDEX IF NOT EXISTS idx_applications_result ON applications (application_result);
CREATE INDEX IF NOT EXISTS idx_applications_year ON applications (admission_year);
CREATE INDEX IF NOT EXISTS idx_applications_major ON applications (major);
CREATE INDEX IF NOT EXISTS idx_applications_undergrad ON applications (undergraduate_school_name);

-- 申请学校参考表：标准校名 -> 院校档位
CREATE TABLE IF NOT EXISTS school_rank (
    standard_name TEXT PRIMARY KEY,
    rank_band     TEXT NOT NULL,
    CONSTRAINT school_rank_band_domain CHECK (
        rank_band IN ('Top 10', 'Top 11-20', 'Top 21-30', 'Top 31-50',
                      'Top 51-100', 'Top 100+', 'Unranked')
    )
);

-- 本科院校参考表：软科榜单
CREATE TABLE IF NOT EXISTS soft_rank (
    standard_name TEXT PRIMARY KEY,
    rank_text     TEXT,
    english_name  TEXT,
    tier          TEXT,
    province      TEXT,
    school_type   TEXT
);

-- 校名匹配结果：每个 (原始校名, 实体类型) 恰好一行
CREATE TABLE IF NOT EXISTS school_mapping (
    id            BIGSERIAL PRIMARY KEY,
    raw_name      TEXT NOT NULL,
    entity_type   TEXT NOT NULL,
    standard_name TEXT,
    rank_band     TEXT,
    rank_text     TEXT,
    match_method  TEXT NOT NULL,
    confidence    NUMERIC(4, 3),
    needs_review  BOOLEAN NOT NULL DEFAULT FALSE,
    candidates    JSONB NOT NULL DEFAULT '[]'::jsonb,
    reviewed      BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT school_mapping_entity_domain CHECK (
        entity_type IN ('applied_school', 'undergraduate_school')
    ),
    CONSTRAINT school_mapping_method_domain CHECK (
        match_method IN ('exact', 'normalized', 'alias', 'fuzzy', 'manual', 'unmatched')
    ),
    CONSTRAINT school_mapping_confidence_range CHECK (
        confidence IS NULL OR (confidence >= 0 AND confidence <= 1)
    ),
    CONSTRAINT school_mapping_review_implies_null CHECK (
        NOT needs_review OR standard_name IS NULL
    ),
    UNIQUE (raw_name, entity_type)
);

COMMENT ON TABLE school_mapping IS '校名匹配结果。需复核的记录 standard_name 必须为空（见 ADR-0001）。';

-- Agent 运行与每一步工具调用，供前端重取 trace 与评测对齐
CREATE TABLE IF NOT EXISTS agent_run (
    run_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    mode        TEXT NOT NULL,
    question    TEXT NOT NULL,
    answer      TEXT,
    status      TEXT NOT NULL DEFAULT 'running',
    error_code  TEXT,
    duration_ms INTEGER,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT agent_run_mode_domain CHECK (mode IN ('llm', 'fallback')),
    CONSTRAINT agent_run_status_domain CHECK (status IN ('running', 'ok', 'error', 'cancelled'))
);

CREATE TABLE IF NOT EXISTS agent_step (
    id         BIGSERIAL PRIMARY KEY,
    run_id     UUID NOT NULL REFERENCES agent_run (run_id) ON DELETE CASCADE,
    step_no    INTEGER NOT NULL,
    tool_name  TEXT NOT NULL,
    args       JSONB NOT NULL DEFAULT '{}'::jsonb,
    ok         BOOLEAN NOT NULL,
    duration_ms INTEGER,
    row_count  INTEGER,
    truncated  BOOLEAN NOT NULL DEFAULT FALSE,
    error_code TEXT,
    summary    TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (run_id, step_no)
);

-- 申请记录 + 双侧校名匹配结果
CREATE OR REPLACE VIEW v_applications_enriched AS
SELECT
    a.*,
    s.standard_name AS school_standard_name,
    s.rank_band     AS school_rank_band,
    s.match_method  AS school_match_method,
    s.confidence    AS school_match_confidence,
    s.needs_review  AS school_needs_review,
    u.standard_name AS undergrad_standard_name,
    u.rank_band     AS undergrad_tier,
    u.rank_text     AS undergrad_rank_text,
    u.match_method  AS undergrad_match_method,
    u.confidence    AS undergrad_match_confidence,
    u.needs_review  AS undergrad_needs_review
FROM applications a
LEFT JOIN school_mapping s
    ON s.entity_type = 'applied_school' AND s.raw_name = a.school_name
LEFT JOIN school_mapping u
    ON u.entity_type = 'undergraduate_school' AND u.raw_name = a.undergraduate_school_name;
