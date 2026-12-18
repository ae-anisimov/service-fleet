# Release checklist

Most of the web UI is checked by the browser tests in `tests/ui/` (see
[development.md](development.md#ui-tests)): accounts and roles, statuses
and actions reaching another user, the action and service logs, error
notifications and refused actions, the disabled pod update button, the
header dropdowns, the narrow window and the theme. This list covers what
they cannot. It takes a few minutes.

## Tests

- [ ] The CI run of the latest push to `develop` is green (the repository's
      Actions tab). CI runs on Linux only.
- [ ] The main suite passes natively on macOS (BSD userland, bash 3.2):

      ```sh
      .venv/bin/python -m pytest
      ```

- [ ] The UI tests pass locally:

      ```sh
      .venv/bin/python -m pytest tests/ui
      ```

## By hand on the development stand

Start the stand with a clean database and open <http://localhost:7770>:

```sh
docker compose -f dev/compose.yaml down
SERVICE_FLEET_CACHE_DIR=/tmp/sf-release docker compose -f dev/compose.yaml up --build -d
```

- [ ] Look over the Services, Pods, Activity, Errors, Users and Settings
      pages in the light and the dark theme: nothing is cut off, overlaps
      or is hard to read.
- [ ] Settings → Theme → **Auto**, then switch the system appearance (on
      macOS: System Settings → Appearance) while the page is open: the page
      follows.
- [ ] Stop cron outside the dashboard:
      `docker compose -f dev/compose.yaml exec pod-linux service cron stop`.
      Within about 5 seconds `cron` turns *Dead* without reloading.

## Pod self-update

The stand cannot run a real pod update: the pod there has no `repo`, `start`
and `stop`. The update itself is covered by the tests in
`tests/agent/test_repo_update.py` (local git repositories); on a real
installation:

- [ ] **Update** the pod from its page. The status shows *Updating*, the
      updater log streams, and the pod becomes *Alive* with the new
      revision.

## Screenshots

- [ ] If the look of the Services page changed, retake
      `docs/images/dashboard-light.png` and `dashboard-dark.png` (the
      Services page of the stand at 1280 px wide, light and dark theme) for
      the README.

## After the check

```sh
docker compose -f dev/compose.yaml down
rm -rf /tmp/sf-release
```
