--BigQuery query name: Connect Opp Home : Time to first action
-- For each GA4 session that showed the delivery home, the first meaningful action and the seconds
-- from session_start to it. Deltas are taken within one session, so a wrong device clock shifts
-- both ends equally.
DECLARE history_days INT64 DEFAULT 28;

WITH events AS (
  SELECT
    user_pseudo_id,
    (SELECT value.int_value FROM UNNEST(event_params) WHERE key = 'ga_session_id') AS session_id,
    event_name,
    event_timestamp,
    (SELECT value.string_value FROM UNNEST(event_params) WHERE key = 'firebase_screen') AS screen,
    (SELECT value.string_value FROM UNNEST(event_params) WHERE key = 'item_name') AS item_name
  FROM `commcare-a57e4.analytics_153906101.events_intraday_*`
  WHERE _TABLE_SUFFIX BETWEEN FORMAT_DATE('%Y%m%d', DATE_SUB(CURRENT_DATE(), INTERVAL history_days DAY))
                          AND FORMAT_DATE('%Y%m%d', CURRENT_DATE())
    AND event_name IN ('session_start', 'screen_view', 'ccc_launch_app', 'menu_screen_item_click',
                       'select_options_menu_item', 'home_button_click')
),
actions AS (
  SELECT
    user_pseudo_id,
    session_id,
    event_timestamp,
    CASE
      WHEN event_name = 'ccc_launch_app' THEN 'start_visit'
      WHEN event_name = 'menu_screen_item_click' THEN 'open_module'
      WHEN event_name = 'select_options_menu_item' AND item_name = 'ConnectActivity_connect_sync' THEN 'sync_action_bar'
      WHEN event_name = 'home_button_click' AND item_name = 'connect_sync_card' THEN 'sync_dashboard_card'
      WHEN event_name = 'home_button_click' AND item_name = 'connect_task_card' THEN 'open_task'
    END AS action
  FROM events
),
sessions AS (
  SELECT
    user_pseudo_id,
    session_id,
    MIN(IF(event_name = 'session_start', event_timestamp, NULL)) AS start_ts,
    LOGICAL_OR(event_name = 'screen_view' AND screen = 'fragment_connect_delivery_home') AS saw_delivery_home
  FROM events
  GROUP BY 1, 2
),
first_actions AS (
  SELECT
    user_pseudo_id,
    session_id,
    ARRAY_AGG(STRUCT(event_timestamp, action) ORDER BY event_timestamp LIMIT 1)[OFFSET(0)] AS first_action
  FROM actions
  WHERE action IS NOT NULL
  GROUP BY 1, 2
),
timed AS (
  SELECT
    f.first_action.action AS action,
    (f.first_action.event_timestamp - s.start_ts) / 1e6 AS seconds_to_action
  FROM sessions s
  JOIN first_actions f USING (user_pseudo_id, session_id)
  WHERE s.saw_delivery_home
    AND s.start_ts IS NOT NULL
    AND f.first_action.event_timestamp >= s.start_ts
),
quantiles AS (
  SELECT action, COUNT(*) AS sessions, APPROX_QUANTILES(seconds_to_action, 100) AS q
  FROM timed
  GROUP BY action
)
SELECT
  action,
  sessions,
  ROUND(100 * sessions / SUM(sessions) OVER (), 1) AS pct_of_sessions,
  ROUND(q[OFFSET(25)]) AS p25_seconds,
  ROUND(q[OFFSET(50)]) AS median_seconds,
  ROUND(q[OFFSET(75)]) AS p75_seconds,
  ROUND(q[OFFSET(90)]) AS p90_seconds
FROM quantiles
ORDER BY sessions DESC;
