# Linux development stand

The stand uses its own files under `dev/`; it does not modify the working
`config/` directory. Compose runs the Flask master, one connected Linux pod,
and a mock HTTP service.

## Start

From the repository root:

```sh
docker compose -f dev/compose.yaml up --build
```

Open <http://localhost:7770> and register the first account. It receives the
administrator role. No default account is created.

## What to explore

- `dev-online` connects to the master and hosts the Linux instances.
- `mac-offline` and `win-offline` are configured with macOS and Windows OS
  values, but have no running containers. Their platform icons appear in the
  dashboard and their `managed-app` instances remain unavailable.
- The `managed-app` service has one instance per pod. The Linux instance has
  Start, Stop, and Update actions. Update calls the
  mock `/update` handler; it waits two seconds, increments the mock version,
  and returns success. Its state and version endpoints are published at
  <http://localhost:18080>.
- The separate `cron` service controls the real Linux cron daemon with
  `service cron start` and `service cron stop`. The pod container uses an init
  process to reap stopped daemons correctly.
- The pod checks its instances in the background every 5 seconds
  (`MONITOR_INTERVAL_SEC`). To see a failure reach an open page, stop cron
  behind the dashboard's back:
  `docker compose -f dev/compose.yaml exec pod-linux service cron stop`.
  The cron row turns dead within a few seconds, without a reload.
- The `failing-update` service has an Update action whose script prints a few
  lines and exits with code 1. Use it to test failure handling: the action log
  ends with the error, and the failure appears as an error from
  `pod dev-online` on the Errors page (bell counter in the header). It has no
  health check, so its status stays idle and Update stays available.

All stand data is bind-mounted from the host, so nothing important lives
inside the containers:

| Host path (`~/.cache/service_fleet/…`) | Container | Contents |
| --- | --- | --- |
| `master/` | `/data/master` (`MASTER_CACHE_PATH`) | `dashboard.sqlite`, `secret_key`, `logs/master.log` |
| `pod-dev-online/` | `/data/pod` (`POD_CACHE_PATH`) | `logs/pod-dev-online.log`, `scripts/`, `action-logs/`, `service-logs/` (logs of the stand's services) |

The SQLite database can be opened directly in a SQLite viewer. Process logs
also go to the container output (`docker compose logs`). Set
`SERVICE_FLEET_CACHE_DIR` to use another host directory.

## Tests

The same image runs the automated tests; the `tests` service has its own
Compose profile, so `up` does not start it:

```sh
docker compose -f dev/compose.yaml run --rm tests
```

It mounts the working copy and needs neither a rebuild after code changes
nor the running stand. See [docs/development.md](../docs/development.md)
for the test layout, the browser tests of the web UI (local only, not in
this image) and the [release checklist](../docs/release-checklist.md).

## Stop and reset

Stop containers with Ctrl+C or:

```sh
docker compose -f dev/compose.yaml down
```

To reset all stand data (database, accounts, logs, pod cache):

```sh
rm -rf "$HOME/.cache/service_fleet"
```

On a Linux host the containers run as root, so these files are root-owned;
use `sudo rm -rf` there.

## Pod updater

The pod updater is not started by Compose. In the application, a pod update
requires configured pod start/stop commands and a repository (see
[repository updates](../docs/configuration.md#repository-updates)). This dev
pod runs the agent directly as its container command and has no update
repository configured, so the updater is not an end-to-end scenario here:
the pod's **Update** button is disabled.

The master reads `MASTER_CONFIG_DIR`, defaulting to the existing `config/`
directory. Compose selects `/workspace/dev/config`. The code and `dev/config`
are copied into the image, so after changing them restart with
`up --build`; a plain `restart` keeps the old files. A configuration error
(for example an unknown key) stops the master: see `docker compose -f
dev/compose.yaml logs master`. `DASHBOARD_TOKEN` can be
overridden in the environment; its default is intended only for local use.
Registration of additional users is allowed by default; an admin can turn it
off on the Settings page (the value is stored in the database). An empty
users table always permits the initial admin registration.
