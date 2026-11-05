--BigQuery query name: Connect Opp Home : Sync entry points
-- Taps on the action bar sync icon against the Dashboard sync card, by week.
DECLARE history_days INT64 DEFAULT 56;

SELECT
  DATE_TRUNC(PARSE_DATE('%Y%m%d', REGEXP_EXTRACT(_TABLE_SUFFIX, r'\d{8}$')), WEEK(MONDAY)) AS week,
  CASE
    WHEN event_name = 'select_options_menu_item' THEN 'action_bar'
    ELSE 'dashboard_card'
  END AS entry_point,
  COUNT(*) AS taps,
  COUNT(DISTINCT user_pseudo_id) AS users
FROM `commcare-a57e4.analytics_153906101.events_intraday_*`
WHERE _TABLE_SUFFIX BETWEEN FORMAT_DATE('%Y%m%d', DATE_SUB(CURRENT_DATE(), INTERVAL history_days DAY))
                        AND FORMAT_DATE('%Y%m%d', CURRENT_DATE())
  AND (
    (event_name = 'select_options_menu_item'
      AND (SELECT value.string_value FROM UNNEST(event_params) WHERE key = 'item_name') = 'ConnectActivity_connect_sync')
    OR (event_name = 'home_button_click'
      AND (SELECT value.string_value FROM UNNEST(event_params) WHERE key = 'item_name') = 'connect_sync_card')
  )
GROUP BY 1, 2
ORDER BY 1, 2;
