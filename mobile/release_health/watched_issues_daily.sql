--BigQuery query name: CommCare Watched Issues : Daily Events

-- The Crashlytics events from CommCare and CommCare LTS, any version, that may match an
-- entry in watched_issues.toml, over the 3 days ending 2 days before today: the days the
-- export holds in full, and enough overlap that a run missed over a weekend loses nothing.
-- This is a coarse filter that keeps every event an entry matches; watched_issues.py does
-- the matching and says which entries were seen.
--
-- The list in the watch CTE is `python watched_issues.py --sql-literal`, and a test fails
-- when it falls behind the TOML. `python watched_issues.py --sql --run-date YYYY-MM-DD`
-- prints this file with the current list, as of that day, ready for bq.
--
-- Reads the exceptions, threads, blame frame, logs and custom keys of those 3 days: 0.86 GB
-- on 2026-12-02, about half a cent. A dry run prices it, since it is one statement.

WITH watch AS (
  SELECT
    JSON_VALUE(t, '$.name') AS name,
    ARRAY(SELECT JSON_VALUE(x, '$') FROM UNNEST(JSON_QUERY_ARRAY(t, '$.error_types')) x) AS error_types,
    JSON_VALUE(t, '$.symbol') AS symbol_re,
    JSON_VALUE(t, '$.type') AS type_re,
    JSON_VALUE(t, '$.message') AS message_re,
    JSON_VALUE(t, '$.log') AS log_re,
    JSON_VALUE(t, '$.invariant') AS invariant
  FROM UNNEST(JSON_QUERY_ARRAY('[{"name":"form-record-not-saved","error_types":[],"symbol":"formrecord.*updateandprocessrecord","type":null,"message":null,"log":null,"invariant":null},{"name":"form-record-not-saved","error_types":[],"symbol":null,"type":"android.*database.*sqlexception","message":"^Failed to update Instance row","log":null,"invariant":null},{"name":"form-cannot-be-decrypted","error_types":[],"symbol":"formuploadutil.*getdecryptcipher","type":null,"message":null,"log":null,"invariant":null},{"name":"encrypted-db-open-crash","error_types":["FATAL"],"symbol":"databaseuseropenhelper.*getwritabledatabase|databaseappopenhelper.*getwritabledatabase|databaseglobalopenhelper.*getwritabledatabase|databaseconnectopenhelper.*getwritabledatabase","type":null,"message":null,"log":null,"invariant":null},{"name":"connect-db-unreadable","error_types":["FATAL","NON_FATAL"],"symbol":"connectdatabasehelper.*gethandle","type":null,"message":null,"log":null,"invariant":null},{"name":"connect-db-unreadable","error_types":[],"symbol":null,"type":"logininvalidatedexception","message":"PERSONALID_DB_STARTUP_ERROR","log":null,"invariant":null},{"name":"sync-encryption-key-missing","error_types":[],"symbol":"datapulltask","type":"java.*lang.*exception","message":"Failed to get or generate encryption key","log":null,"invariant":null},{"name":"personalid-login-rule-broken","error_types":[],"symbol":null,"type":"illegalstateexception","message":"Duplicate Connect username in UserKeyRecord storage","log":null,"invariant":null},{"name":"personalid-login-rule-broken","error_types":[],"symbol":null,"type":"illegalstateexception","message":"Connect launch reached login with no Connect username","log":null,"invariant":null},{"name":"personalid-credentials-rejected","error_types":[],"symbol":null,"type":"logininvalidatedexception","message":"PERSONALID_LOST_CONFIGURATION_ERROR","log":null,"invariant":null},{"name":"user-data-in-report","error_types":[],"symbol":null,"type":null,"message":"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\\\\.[A-Za-z0-9-]+)*\\\\.[A-Za-z]{2,}|\\\\+[1-9][0-9]{8,14}\\\\b","log":null,"invariant":null},{"name":"user-data-in-report","error_types":[],"symbol":null,"type":null,"message":null,"log":"^.*?([A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\\\\.[A-Za-z0-9-]+)*\\\\.[A-Za-z]{2,}|\\\\+[1-9][0-9]{8,14}\\\\b)","invariant":null}]')) AS t
),

raw AS (
  SELECT 'commcare' AS app, event_id, issue_id, error_type, event_timestamp, installation_uuid,
         application.display_version AS app_version, custom_keys, exceptions, threads,
         blame_frame.symbol AS blame_symbol, logs
  FROM `commcare-a57e4.firebase_crashlytics.org_commcare_dalvik_ANDROID`
  WHERE event_timestamp >= TIMESTAMP(DATE_SUB(CURRENT_DATE(), INTERVAL 4 DAY))
    AND event_timestamp < TIMESTAMP(DATE_SUB(CURRENT_DATE(), INTERVAL 1 DAY))
  UNION ALL
  SELECT 'lts', event_id, issue_id, error_type, event_timestamp, installation_uuid,
         application.display_version, custom_keys, exceptions, threads,
         blame_frame.symbol, logs
  FROM `commcare-a57e4.firebase_crashlytics.org_commcare_lts_ANDROID`
  WHERE event_timestamp >= TIMESTAMP(DATE_SUB(CURRENT_DATE(), INTERVAL 4 DAY))
    AND event_timestamp < TIMESTAMP(DATE_SUB(CURRENT_DATE(), INTERVAL 1 DAY))
),

-- Names are compared lowercased with their punctuation taken out, as watched_issues.py
-- normalizes them, so ConnectDatabaseHelper$1.getHandle reads connectdatabasehelper1gethandle.
events AS (
  SELECT
    r.*,
    ARRAY(
      SELECT REGEXP_REPLACE(LOWER(s), r'[^a-z0-9]', '')
      FROM (
        SELECT f.symbol AS s FROM UNNEST(r.exceptions) x, UNNEST(x.frames) f
        UNION ALL
        SELECT f.symbol FROM UNNEST(r.threads) th, UNNEST(th.frames) f WHERE th.blamed OR th.crashed
        UNION ALL
        SELECT r.blame_symbol
      )
      WHERE s IS NOT NULL
    ) AS symbols_n,
    ARRAY(SELECT REGEXP_REPLACE(LOWER(x.type), r'[^a-z0-9]', '') FROM UNNEST(r.exceptions) x WHERE x.type IS NOT NULL) AS types_n,
    (SELECT TRIM(k.value) FROM UNNEST(r.custom_keys) k WHERE k.key = 'invariant' LIMIT 1) AS invariant
  FROM raw r
),

-- An event is kept when every matcher one [[watch.match]] table gives holds, loosely.
matched AS (
  SELECT e.*
  FROM events e
  WHERE EXISTS (
    SELECT 1
    FROM watch w
    WHERE (ARRAY_LENGTH(w.error_types) = 0 OR e.error_type IN UNNEST(w.error_types))
      AND (w.symbol_re IS NULL OR EXISTS (SELECT 1 FROM UNNEST(e.symbols_n) s WHERE REGEXP_CONTAINS(s, w.symbol_re)))
      AND (w.type_re IS NULL OR EXISTS (SELECT 1 FROM UNNEST(e.types_n) s WHERE REGEXP_CONTAINS(s, w.type_re)))
      AND (w.message_re IS NULL OR EXISTS (
            SELECT 1 FROM UNNEST(e.exceptions) x WHERE REGEXP_CONTAINS(x.exception_message, w.message_re)))
      AND (w.log_re IS NULL OR EXISTS (SELECT 1 FROM UNNEST(e.logs) l WHERE REGEXP_CONTAINS(l.message, w.log_re)))
      AND (w.invariant IS NULL OR e.invariant = w.invariant)
  )
)

-- Only the custom keys the counts need, the blamed or crashed threads, and the log lines a
-- log matcher could match, so the result carries no more of the report than it must.
SELECT
  app,
  event_id,
  issue_id,
  error_type,
  FORMAT_TIMESTAMP('%Y-%m-%d %H:%M:%S UTC', event_timestamp) AS event_timestamp,
  installation_uuid,
  app_version,
  ARRAY(SELECT AS STRUCT k.key, k.value FROM UNNEST(custom_keys) k
        WHERE k.key IN ('device_id', 'domain', 'invariant')) AS custom_keys,
  ARRAY(SELECT AS STRUCT x.type, x.exception_message,
               ARRAY(SELECT AS STRUCT f.symbol FROM UNNEST(x.frames) f WITH OFFSET fo ORDER BY fo) AS frames
        FROM UNNEST(exceptions) x WITH OFFSET xo ORDER BY xo) AS exceptions,
  ARRAY(SELECT AS STRUCT th.blamed, th.crashed,
               ARRAY(SELECT AS STRUCT f.symbol FROM UNNEST(th.frames) f WITH OFFSET fo ORDER BY fo) AS frames
        FROM UNNEST(threads) th WITH OFFSET tho
        WHERE th.blamed OR th.crashed ORDER BY tho) AS threads,
  STRUCT(blame_symbol AS symbol) AS blame_frame,
  ARRAY(SELECT AS STRUCT l.message FROM UNNEST(logs) l WITH OFFSET lo
        WHERE EXISTS (SELECT 1 FROM watch w WHERE REGEXP_CONTAINS(l.message, w.log_re)) ORDER BY lo) AS logs,
  DATE_SUB(CURRENT_DATE(), INTERVAL 4 DAY) AS window_start,
  DATE_SUB(CURRENT_DATE(), INTERVAL 2 DAY) AS data_through
FROM matched
ORDER BY event_timestamp, event_id
