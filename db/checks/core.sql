-- 数据层断言：只看原始表与参考表，不依赖校名映射。
-- 运行：python -m db.run_checks core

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
            || (SELECT count(*) FROM soft_rank)::text || ' soft-rank rows');
