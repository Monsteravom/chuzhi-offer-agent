-- 可执行数据断言。每条返回 check_name / passed / detail。
-- 运行：python -m db.run_checks  （任一 passed=false 时退出码为 1）

WITH missing AS (
    SELECT count(*) AS n
    FROM (
        SELECT DISTINCT school_name AS raw
        FROM applications
        WHERE school_name IS NOT NULL
        EXCEPT
        SELECT raw_name FROM school_mapping WHERE entity_type = 'applied_school'
    ) a
),
missing_undergrad AS (
    SELECT count(*) AS n
    FROM (
        SELECT DISTINCT undergraduate_school_name AS raw
        FROM applications
        WHERE undergraduate_school_name IS NOT NULL
        EXCEPT
        SELECT raw_name FROM school_mapping WHERE entity_type = 'undergraduate_school'
    ) u
),
orphans AS (
    SELECT count(*) AS n
    FROM school_mapping m
    WHERE NOT EXISTS (
        SELECT 1 FROM applications a
        WHERE (m.entity_type = 'applied_school' AND a.school_name = m.raw_name)
           OR (m.entity_type = 'undergraduate_school' AND a.undergraduate_school_name = m.raw_name)
    )
),
bad_refs AS (
    SELECT count(*) AS n
    FROM school_mapping m
    WHERE m.standard_name IS NOT NULL
      AND NOT (
        (m.entity_type = 'applied_school' AND EXISTS (
            SELECT 1 FROM school_rank s WHERE s.standard_name = m.standard_name))
        OR
        (m.entity_type = 'undergraduate_school' AND EXISTS (
            SELECT 1 FROM soft_rank s WHERE s.standard_name = m.standard_name))
      )
),
review_violations AS (
    SELECT count(*) AS n
    FROM school_mapping
    WHERE needs_review AND standard_name IS NOT NULL
),
applied_coverage AS (
    SELECT
        count(*) FILTER (WHERE standard_name IS NOT NULL)::numeric / NULLIF(count(*), 0) AS rate,
        count(*) AS total
    FROM school_mapping WHERE entity_type = 'applied_school'
),
undergrad_coverage AS (
    SELECT
        count(*) FILTER (WHERE standard_name IS NOT NULL)::numeric / NULLIF(count(*), 0) AS rate,
        count(*) AS total
    FROM school_mapping WHERE entity_type = 'undergraduate_school'
)
SELECT 'applications row count is 9191' AS check_name,
       (SELECT count(*) = 9191 FROM applications) AS passed,
       (SELECT count(*)::text || ' rows' FROM applications) AS detail
UNION ALL
SELECT 'application_result only uses the five canonical values',
       (SELECT count(*) = 0 FROM applications
         WHERE application_result NOT IN ('AD无奖', 'AD小奖', 'Offer', 'Reject', 'Waiting')),
       (SELECT count(DISTINCT application_result)::text || ' distinct values' FROM applications)
UNION ALL
SELECT 'result_school_country is a constant field',
       (SELECT count(DISTINCT coalesce(result_school_country, '<null>')) = 1 FROM applications),
       (SELECT string_agg(DISTINCT coalesce(result_school_country, '<null>'), ', ') FROM applications)
UNION ALL
SELECT 'applications.id is unique and positive',
       (SELECT count(*) = count(DISTINCT id) AND min(id) > 0 FROM applications),
       (SELECT count(*)::text || ' ids' FROM applications)
UNION ALL
SELECT 'reference tables have the expected row counts',
       (SELECT (SELECT count(*) FROM school_rank) = 382
           AND (SELECT count(*) FROM soft_rank) = 839),
       (SELECT (SELECT count(*) FROM school_rank)::text || ' schools, '
            || (SELECT count(*) FROM soft_rank)::text || ' soft-rank rows')
UNION ALL
SELECT 'every distinct raw school name has a mapping row',
       ((SELECT n FROM missing) = 0 AND (SELECT n FROM missing_undergrad) = 0),
       (SELECT 'missing applied=' || (SELECT n FROM missing)::text
            || ', missing undergrad=' || (SELECT n FROM missing_undergrad)::text)
UNION ALL
SELECT 'school_mapping contains no orphan raw names',
       ((SELECT n FROM orphans) = 0),
       (SELECT (SELECT n FROM orphans)::text || ' orphan rows')
UNION ALL
SELECT 'mapping standard names exist in their reference table',
       ((SELECT n FROM bad_refs) = 0),
       (SELECT (SELECT n FROM bad_refs)::text || ' dangling standard names')
UNION ALL
SELECT 'needs_review never carries a standard name',
       ((SELECT n FROM review_violations) = 0),
       (SELECT (SELECT n FROM review_violations)::text || ' violations')
UNION ALL
SELECT 'applied-school resolution coverage is at least 90%',
       (SELECT coalesce(rate, 0) >= 0.90 FROM applied_coverage),
       (SELECT round(coalesce(rate, 0) * 100, 1)::text || '% of '
            || total::text || ' raw names' FROM applied_coverage)
UNION ALL
SELECT 'undergraduate-school resolution coverage is at least 65%',
       (SELECT coalesce(rate, 0) >= 0.65 FROM undergrad_coverage),
       (SELECT round(coalesce(rate, 0) * 100, 1)::text || '% of '
            || total::text || ' raw names' FROM undergrad_coverage);
