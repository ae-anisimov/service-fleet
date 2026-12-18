# Environment variables

| Process | Variable | Required | Purpose |
| --- | --- | --- | --- |
| Master | `DASHBOARD_TOKEN` | Yes | Shared token used to authenticate pod agents |
| Master | `MASTER_CACHE_PATH` | Yes | Directory for master data: logs, session secret, and the default SQLite database |
| Master | `MASTER_CONFIG_DIR` | No | YAML configuration directory; defaults to `config/` |
| Master | `DATABASE_URL` | No | SQLAlchemy URL; defaults to SQLite at `$MASTER_CACHE_PATH/dashboard.sqlite` |
| Master | `STATUS_UPDATE_INTERVAL_SEC` | No | Opening a page asks the pods to check its instances, at most once per this interval however many pages are opened; defaults to `5` |
| Master | `SECRET_KEY` | No | Flask session secret; by default a random key is generated once and kept in `$MASTER_CACHE_PATH/secret_key` |
| Master | `CORS_ALLOWED_ORIGINS` | No | Comma-separated origins allowed to open browser Socket.IO connections, or `*`; defaults to same-origin only |
| Pod | `DASHBOARD_TOKEN` | Yes | Must match the master token |
| Pod | `DASHBOARD_URL` | Yes | Master URL reachable from the pod |
| Pod | `POD_NAME` | Yes | Pod key from the master configuration |
| Pod | `POD_CACHE_PATH` | Yes | Directory for pod data: logs, generated scripts, and the action-log spool |
| Pod | `POD_LOGS_PATH` | No | Temporary action-log spool; defaults to `$POD_CACHE_PATH/action-logs` |
| Pod | `RECONNECT_RETRY_INTERVAL_SEC` | No | Delay between connection retries; defaults to `5` |
| Pod | `HEALTHCHECK_RETRY_COUNT` | No | Health-check attempts after an action; defaults to `10` |
| Pod | `HEALTHCHECK_DELAY_SEC` | No | Delay between health-check attempts; defaults to `1` |
| Pod | `BUSYCHECK_RETRY_COUNT` | No | Busy-check attempts before stop/update; defaults to `60` |
| Pod | `BUSYCHECK_RETRY_DELAY_SEC` | No | Delay between busy-check attempts; defaults to `10` |
| Pod | `MONITOR_INTERVAL_SEC` | No | Background health checks of all the pod's instances; changes reach open pages without reloading. Defaults to `30`; `0` turns them off |
| Pod | `CHECK_TIMEOUT_SEC` | No | Timeout of one health or busy check; defaults to `10`. A timed-out check counts as failed (a busy check: as not busy) |

## How statuses are kept current

- Each pod checks all its instances every `MONITOR_INTERVAL_SEC` and sends
  only the changes. A service that fails while a page is open turns red
  within that interval, without a reload.
- Opening a page also asks the pods to check its instances right away, so
  the page is current a moment after it loads. Within
  `STATUS_UPDATE_INTERVAL_SEC` of the previous request these checks are not
  repeated, however many users open pages.
- An instance running an action is not checked: the action reports its
  status itself. A pod that disconnects is shown as dead at once.

## Data, database and logs

The master creates five tables on startup: `users`, `users_activity`,
`latest_action_logs`, `error_events`, and `app_settings`. `latest_action_logs`
stores the most recent completed action log for each configured pod or
instance; `error_events` keeps the latest 1000 errors for the Errors page;
`app_settings` holds application settings (see
[operations.md](operations.md#application-settings)).

Process logs go to `$MASTER_CACHE_PATH/logs/master.log`,
`$POD_CACHE_PATH/logs/pod-<name>.log`, and
`$POD_CACHE_PATH/logs/updater-<name>.log` (rotated at 2 MB, two backups kept),
and are also
written to the console (stderr). Unhandled exceptions, including those in
Socket.IO handlers and pod worker threads, are logged with a traceback.
Per-request HTTP access lines are not logged. Temporary JSON action logs go
to `$POD_CACHE_PATH/action-logs/`; completed action logs remain in the master
database.
The pod only manages `*.json` files in `POD_LOGS_PATH`, but use a dedicated
directory for it. Service output files stay at the paths configured in each
pod's YAML.
