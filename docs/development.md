# Development

## Testing

The tests run in the development image (Python 3.13, the pinned
dependencies, Linux with bash), against the working copy:

```sh
docker compose -f dev/compose.yaml run --rm tests
```

Extra pytest arguments go after the service name, for example
`docker compose -f dev/compose.yaml run --rm tests python -m pytest tests/unit -k extends`.
The tests do not need the stand to be running and do not touch its data.

On macOS the same suite runs natively, which checks the pod's scripts
against the BSD userland and the stock bash 3.2. CI runs the suite on Linux
only, so this native run is part of the
[release checklist](release-checklist.md). Use the project's virtual
environment with Python 3.13:

```sh
python3.13 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```

Run both before a release when the pod's scripts or process handling
change.

| Directory | What it covers |
| --- | --- |
| `tests/unit/` | Configuration templating (`extends`, `from`, `from_env`, `find`/`replace`, merging of many files, the shipped configurations), users, roles and settings, error events, process helpers, the action log spool |
| `tests/integration/` | The master with logged-in users and simulated pods: registration and login, permissions, status and log signals reaching every user, actions, pod errors, pod self-update |
| `tests/agent/` | The pod agent running real start/stop/update/health-check scripts in a temporary directory, service logs, failing updates, repository updates and the pod self-update against local git repositories, the updater |
| `tests/ui/` | The web UI in a real browser (Chromium through Playwright); local only, see below |

### UI tests

`tests/ui/` drives the web UI in headless Chromium. Each run starts its own
master and pod agent (`master.py` and `pod.py`, as separate processes on a
free port, with data in a temporary directory). Their services are bash
commands on files, so the tests can also change a service behind the
dashboard's back. The tests do not need the stand and do not touch its data.

The UI tests run only from a local checkout, on macOS or Linux: they are not
part of the Docker image, the CI or the plain `pytest` run (the root
`pytest.ini` skips `tests/ui`, which has its own). Install Playwright and
Chromium into `.venv` once (about 600 MB; deleting `.venv` removes them):

```sh
tests/ui/install.sh
```

On Linux Chromium may also need system libraries; the script prints the
`sudo` command that installs them. Then run:

```sh
.venv/bin/python -m pytest tests/ui
```

A run takes about 20 seconds. Useful pytest-playwright options:
`--headed` shows the browser, `--slowmo 500` slows each step down, and
`--tracing retain-on-failure` saves a trace of a failed test to
`tests/ui/test-results/` (open it with `.venv/bin/playwright show-trace <file>`).

What the UI tests cannot check is left in
[`release-checklist.md`](release-checklist.md).

## Contributing

Issues and pull requests are welcome. For behavior changes, include the
configuration or scenario affected and describe how you verified the change,
and run the tests.

The code targets Python 3.13 (the Docker image version), on Linux and macOS:
use built-in generic types (`list[str]`, `X | None`), `collections.abc`
rather than the old `typing` aliases, `type` statements for type aliases and
the `def f[T](...)` syntax instead of `TypeVar`.

The web UI has a fixed minimum width (`--app-min-width` in
`app/master/static/css/style.css`): a narrower window scrolls horizontally
instead of wrapping the navigation bar and tables, and phones zoom out to fit
the page.
