# Connect Opp Home metrics

Queries for [CCCT-2763](https://dimagi.atlassian.net/browse/CCCT-2763): how workers use the Opportunity Home's delivery surfaces.

| Query | Events it reads |
|---|---|
| `first_action.sql` | `session_start`, then the first `ccc_launch_app`, `menu_screen_item_click`, Connect sync or task card tap, in sessions that showed the delivery home |
| `tab_visits.sql` | `ccc_tab_change` (`ccc_tab_key`, or the translated label mapped back to a tab on older versions) and the delivery home `screen_view` |
| `sync_entry_points.sql` | `select_options_menu_item` `ConnectActivity_connect_sync` against `home_button_click` `connect_sync_card` |
| `unsent_forms_at_session_end.sql` | `common_commcare_event` with `item_id = session_end` |

The sync card, task card and session-end events ship with commcare-android's CCCT-2763 change, so those rows are empty for releases before it.
