--BigQuery query name: Connect Opp Home : Unsent forms at session end
-- From the session_end common_commcare_event: value is the unsent form count and time_in_minutes
-- the oldest unsent form's age. Logout includes every closed session, such as switching apps.
DECLARE history_days INT64 DEFAULT 28;

WITH session_ends AS (
  SELECT
    user_pseudo_id,
    (SELECT value.string_value FROM UNNEST(event_params) WHERE key = 'reason') AS reason,
    (SELECT value.int_value FROM UNNEST(event_params) WHERE key = 'value') AS unsent_forms,
    (SELECT value.int_value FROM UNNEST(event_params) WHERE key = 'time_in_minutes') AS oldest_unsent_minutes
  FROM `commcare-a57e4.analytics_153906101.events_intraday_*`
  WHERE _TABLE_SUFFIX BETWEEN FORMAT_DATE('%Y%m%d', DATE_SUB(CURRENT_DATE(), INTERVAL history_days DAY))
                          AND FORMAT_DATE('%Y%m%d', CURRENT_DATE())
    AND event_name = 'common_commcare_event'
    AND (SELECT value.string_value FROM UNNEST(event_params) WHERE key = 'item_id') = 'session_end'
),
summary AS (
  SELECT
    reason,
    COUNT(*) AS sessions,
    COUNTIF(unsent_forms > 0) AS sessions_with_unsent,
    APPROX_QUANTILES(IF(unsent_forms > 0, unsent_forms, NULL), 100) AS unsent_q,
    APPROX_QUANTILES(oldest_unsent_minutes, 100) AS age_q
  FROM session_ends
  GROUP BY reason
)
SELECT
  reason,
  sessions,
  sessions_with_unsent,
  ROUND(100 * sessions_with_unsent / sessions, 1) AS pct_with_unsent,
  unsent_q[OFFSET(50)] AS median_unsent_when_any,
  unsent_q[OFFSET(90)] AS p90_unsent_when_any,
  ROUND(age_q[OFFSET(50)] / 60, 1) AS median_oldest_unsent_hours,
  ROUND(age_q[OFFSET(90)] / 60, 1) AS p90_oldest_unsent_hours
FROM summary
ORDER BY sessions DESC;
