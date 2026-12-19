# Architecture

How Service Fleet is built and why. What the system does for its users is
in the reference documents ([configuration](configuration.md),
[environment](environment.md), [operations](operations.md)); this page is
for changing it.

## Components

```text
browser ──/app──┐                       ┌──/pod── pod agent (pod.py)
                │   master (master.py)  │           runs bash scripts
browser ──/app──┼── Flask + Socket.IO ──┼──/pod── pod agent
                │   SQLAlchemy, YAML    │
                └───────────────────────┴──/pod── updater (updater.py)
                                                  only during a self-update
```

| Process | Code | Role |
| --- | --- | --- |
| Master | `master.py` → `app/master/server.py` (`AppManager`) | Loads the YAML configuration, serves the web UI and the HTTP API, keeps users, the activity log, errors and the latest action logs in the database, routes commands from browsers to pods |
| Pod agent | `pod.py` → `app/pod/agent.py` (`PodManager`, `InstanceManager`, `ShellScriptBuilder`) | Connects to the master, turns the configuration it receives into bash scripts and runs them: actions, health and busy checks, revision and version reads |
| Updater | `updater.py` → `app/updater.py` | Started by a pod agent for its self-update; runs the update script while the agent is stopped and streams its log |

Shared code: `app/config/` (YAML loader, configuration types, constants
read from the environment), `app/utils/` (processes, git, logging, the
error-handling decorator).

The master runs on gevent (`monkey.patch_all()` first); the pod agent and
the updater use plain threads and the `python-socketio` client.

## Socket.IO protocol

Two namespaces. `/app` accepts only logged-in browser sessions; `/pod`
accepts pod agents and updaters that send `Authorization: <DASHBOARD_TOKEN>`
and `Pod-Name` (an agent, with `Revision-*` headers of its checkout) or
`Pod-Updater` (an updater). A newer connection with the same name replaces
the older one.

| Event | From → to | Purpose |
| --- | --- | --- |
| `get_pod_states`, `get_instances_for_*` | browser → master | Initial data of a page |
| `run_instance_action`, `run_update_pod` | browser → master → pod | An action or a pod update; the master checks the role first |
| `fetch_instance_log`, `fetch_action_log` | browser → master (→ pod) | A service log file (read on the pod) or an action log (kept by the master) |
| `get_unread_errors` | browser → master | Unread error counter |
| `pod_updated`, `instance_updated`, `error_events_updated` | master → browsers | Live state changes |
| `init_pod` | master → pod | The pod's and its instances' configuration, on every connect |
| `refresh_instances` | master → pod | Check these instances now (a page was opened) |
| `update_instance_state` | pod → master | Status, revision, URL of an instance; only changes are sent |
| `update_action_log` | pod or updater → master | Action log lines in chunks, the last one marked `final` |
| `report_error` | pod or updater → master | A logged error, buffered while disconnected |

Handlers return `{'success': True, 'data': ...}` or
`{'success': False, 'error': '...'}` (`gen_msg`, `gen_error_msg`); the
browser shows an error in a modal window.

## From YAML to a command on a host

1. `app/config/loader.py` merges every `*.yaml`/`*.yml` of
   `MASTER_CONFIG_DIR` in path order and resolves `extends`, `from`,
   `from_env` and `find`/`replace`.
2. `app/config/master.py` (`MasterConfig`) checks the keys and builds a
   `PodConfig` per pod and an `InstanceConfig` per instance. Errors stop the
   master at start (`ConfigError`).
3. When an agent connects, the master sends `init_pod` with the pod's and
   its instances' configuration as dictionaries.
4. The agent writes one bash script per command into
   `$POD_CACHE_PATH/scripts/<id>.<name>.sh`: `#!/bin/bash`, `set -e`, the
   exported environment, then the configured lines. Scripts are rewritten
   only when their content changes.
5. Actions and checks run these scripts with `bash`, each action in its own
   thread; their output is the action log.

The environment of a script, from lowest to highest priority: the root
`env`, the pod's `env`, the instance's `env`. The agent also sets its own
variables, which the configuration should not set: `INSTANCE_ID`,
`SERVICE_NAME`, `INSTANCE_NAME`, `INSTANCE_PORT_<n>`, `INSTANCE_URL`, the
pod's constants from its environment, `POD_TOOLS_PATH` and
`POD_PYTHON_PATH`.

## Statuses

- Each pod checks all its instances every `MONITOR_INTERVAL_SEC` and sends
  only the changes. A service that fails while a page is open turns red
  within that interval, without a reload.
- Opening a page asks the pods to check its instances right away
  (`refresh_instances`). Within `STATUS_UPDATE_INTERVAL_SEC` of the
  previous request these checks are not repeated, however many users open
  pages.
- An instance running an action is not checked: the action reports its
  status itself. A pod that disconnects is shown as dead at once.

## Action logs and errors

An action log is spooled on the pod to `$POD_LOGS_PATH/<id>.json` while
its lines are sent. If the master is unreachable the file stays, and the
agent sends it after `init_pod` on the next connection; the master keeps the
last completed log of each pod and instance in `latest_action_logs`.

Every record logged at `ERROR` or above becomes an error event. Pods and
updaters send theirs with `report_error`, buffering up to 100 while
disconnected; the master stores the latest 1000 in `error_events`.

## Pod self-update

1. The agent checks that the pod has `repo`, `start` and `stop` and that no
   action runs, writes the update script and starts `updater.py` in a new
   session, then disconnects.
2. The updater connects as `Pod-Updater`; the master shows the pod as
   updating. The update script fetches and checks the revision, runs `stop`
   (which stops the old agent), checks out, runs `start`.
3. The new agent connects while the updater still runs: the master keeps
   it pending and initializes it when the updater disconnects. If no agent
   comes back, the pod stays dead.

The steps of the script are in
[configuration.md](configuration.md#repository-updates).

## Data

SQLite by default (`$MASTER_CACHE_PATH/dashboard.sqlite`), any SQLAlchemy
URL through `DATABASE_URL`. Tables are created at start; there are no
migrations. The tables are listed in
[environment.md](environment.md#data-database-and-logs).

Roles, from least to most: `readonly` (sees everything, runs nothing),
`operator` (runs actions and updates, sees errors and activity), `admin`
(users and settings). Pages and API routes are guarded by
`roles_required`, Socket.IO handlers check the role themselves.

## Design decisions

| Decision | Why |
| --- | --- |
| Commands are bash scripts generated by the agent | Any host tool works without a plugin; a script on disk can be read and run by hand when something fails |
| The configuration lives only on the master and is sent on every connect | One place to change it; a pod needs no files besides its environment |
| Pods connect to the master, never the other way | Pods can sit behind NAT or a firewall; only the master needs an open port |
| Configuration values are quoted for the shell but `$VAR` still expands | Values may reference other variables; the YAML is trusted like code |
| User input (revision, username) goes through `shlex.quote` | It must never be run by the shell |
| A repository update fetches and checks the revision before `stop` | A pod stopped by a failed update cannot start itself again |
| Checkout is fast-forward only | Commits made on a host by hand are never lost |
| Errors are stored in the master's database, not only in log files | Operators see them in the UI without access to the hosts |
| One version, no migrations or compatibility code | There are no old installations to support yet |
