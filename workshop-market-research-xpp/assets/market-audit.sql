-- Run against market/market.sqlite, using sqlite3 -readonly.
SELECT 'product' AS kind,count(*) AS latest FROM product_current
UNION ALL SELECT 'keyword',count(*) FROM keyword_current
UNION ALL SELECT 'scene',count(*) FROM scene_current
UNION ALL SELECT 'observation',count(*) FROM observation_current;
SELECT source, operation, status, count(*) AS attempts
FROM attempts GROUP BY source, operation, status ORDER BY source, operation, status;
SELECT json_extract(data,'$.object_type') AS object_type,
       json_extract(data,'$.period_kind') AS period_kind,
       json_extract(data,'$.metric') AS metric,
       count(*) AS observed_or_missing,
       count(json_extract(data,'$.value')) AS with_value,
       count(DISTINCT json_extract(data,'$.object')) AS objects
FROM observation_current GROUP BY object_type,period_kind,metric;
SELECT obs.key, obs.revision, obs.attempt, obs.locator
FROM observation AS obs
WHERE obs.key IN (SELECT key FROM observation GROUP BY key HAVING count(*)>1)
ORDER BY obs.key,obs.revision;
