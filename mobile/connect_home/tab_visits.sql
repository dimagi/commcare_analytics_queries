--BigQuery query name: Connect Opp Home : Tab visits
-- ccc_tab_change sends ccc_tab_key from CCCT-2763 on. Older versions send only the translated
-- tab label, so each translation is mapped back to its tab.
-- It only fires on a change: visits to the tab the page opens on are counted as home_opened.
-- legacy_progress is the tab of the delivery screen that Opp Home replaced.
DECLARE history_days INT64 DEFAULT 28;

WITH tab_labels AS (
  SELECT label, tab
  FROM UNNEST([
    STRUCT('Dashboard' AS label, 'dashboard' AS tab), ('Dashbord', 'dashboard'), ('Dashibodi', 'dashboard'),
    ('Painel', 'dashboard'), ('Panel', 'dashboard'), ('Skydelis', 'dashboard'), ('Tableau de bord', 'dashboard'),
    ('डैशबोर्ड', 'dashboard'), ('ዳሽቦርድ', 'dashboard'),
    ('Payment', 'payment'), ('Biyan kuɗi', 'payment'), ('Malipo', 'payment'), ('Mokėjimas', 'payment'),
    ('Pagamento', 'payment'), ('Pago', 'payment'), ('Paiement', 'payment'), ('भुगतान', 'payment'), ('ክፍሊት', 'payment'),
    ('Visits', 'visits'), ('Besøk', 'visits'), ('Visitas', 'visits'), ('Visites', 'visits'), ('Vizitai', 'visits'),
    ('Ziara', 'visits'), ('Ziyarce-ziyarce', 'visits'), ('विज़िट', 'visits'), ('ምብጻሓት', 'visits'),
    ('More', 'more'), ('Daugiau', 'more'), ('Mais', 'more'), ('Mer', 'more'), ('Más', 'more'), ('Plus', 'more'),
    ('Zaidi', 'more'), ('Ƙari', 'more'), ('अधिक', 'more'), ('ተወሳኺ', 'more'),
    ('Progress', 'legacy_progress'), ('Progrès', 'legacy_progress')
  ])
),
events AS (
  SELECT
    user_pseudo_id,
    event_name,
    (SELECT value.string_value FROM UNNEST(event_params) WHERE key = 'ccc_tab_key') AS tab_key,
    (SELECT value.string_value FROM UNNEST(event_params) WHERE key = 'ccc_tab_change_name') AS tab_label,
    (SELECT value.string_value FROM UNNEST(event_params) WHERE key = 'firebase_screen') AS screen
  FROM `commcare-a57e4.analytics_153906101.events_intraday_*`
  WHERE _TABLE_SUFFIX BETWEEN FORMAT_DATE('%Y%m%d', DATE_SUB(CURRENT_DATE(), INTERVAL history_days DAY))
                          AND FORMAT_DATE('%Y%m%d', CURRENT_DATE())
    AND event_name IN ('ccc_tab_change', 'screen_view')
)
SELECT
  CASE
    WHEN e.event_name = 'screen_view' THEN 'home_opened'
    ELSE COALESCE(e.tab_key, l.tab, CONCAT('unmapped: ', e.tab_label))
  END AS tab,
  COUNT(*) AS visits,
  COUNT(DISTINCT e.user_pseudo_id) AS users
FROM events e
LEFT JOIN tab_labels l ON l.label = e.tab_label
WHERE e.event_name = 'ccc_tab_change'
   OR e.screen = 'fragment_connect_delivery_home'
GROUP BY 1
ORDER BY visits DESC;
