-- 映射层断言：依赖 school_mapping 已被构建。
-- 运行：python -m db.run_checks mapping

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
applied_record_coverage AS (
    SELECT
        count(*) FILTER (WHERE m.standard_name IS NOT NULL)::numeric
            / NULLIF(count(*), 0) AS rate,
        count(*) AS total
    FROM applications a
    JOIN school_mapping m
        ON m.entity_type = 'applied_school' AND m.raw_name = a.school_name
    WHERE a.school_name IS NOT NULL
),
undergrad_record_coverage AS (
    SELECT
        count(*) FILTER (WHERE m.standard_name IS NOT NULL)::numeric
            / NULLIF(count(*), 0) AS rate,
        count(*) AS total
    FROM applications a
    JOIN school_mapping m
        ON m.entity_type = 'undergraduate_school'
        AND m.raw_name = a.undergraduate_school_name
    WHERE a.undergraduate_school_name IS NOT NULL
)
SELECT 'every distinct raw school name has a mapping row' AS check_name,
       ((SELECT n FROM missing) = 0 AND (SELECT n FROM missing_undergrad) = 0) AS passed,
       (SELECT 'missing applied=' || (SELECT n FROM missing)::text
            || ', missing undergrad=' || (SELECT n FROM missing_undergrad)::text) AS detail
UNION ALL
SELECT 'school_mapping contains no orphan raw names' AS check_name,
       ((SELECT n FROM orphans) = 0) AS passed,
       (SELECT (SELECT n FROM orphans)::text || ' orphan rows') AS detail
UNION ALL
SELECT 'mapping standard names exist in their reference table' AS check_name,
       ((SELECT n FROM bad_refs) = 0) AS passed,
       (SELECT (SELECT n FROM bad_refs)::text || ' dangling standard names') AS detail
UNION ALL
SELECT 'needs_review never carries a standard name' AS check_name,
       ((SELECT n FROM review_violations) = 0) AS passed,
       (SELECT (SELECT n FROM review_violations)::text || ' violations') AS detail
UNION ALL
SELECT 'applied-school record coverage is at least 70%' AS check_name,
       (SELECT coalesce(rate, 0) >= 0.70 FROM applied_record_coverage) AS passed,
       (SELECT round(coalesce(rate, 0) * 100, 1)::text || '% of '
            || total::text || ' records' FROM applied_record_coverage) AS detail
UNION ALL
SELECT 'undergraduate-school record coverage is at least 65%' AS check_name,
       (SELECT coalesce(rate, 0) >= 0.65 FROM undergrad_record_coverage) AS passed,
       (SELECT round(coalesce(rate, 0) * 100, 1)::text || '% of '
            || total::text || ' records' FROM undergrad_record_coverage) AS detail;
