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
and run the tests. How the code is organized and why is in
[architecture.md](architecture.md).

## Code conventions

### Python

- Python 3.13 only (the Docker image version), on Linux and macOS: built-in
  generic types (`list[str]`, `X | None`), `collections.abc` rather than the
  old `typing` aliases, `type` statements for type aliases and the
  `def f[T](...)` syntax instead of `TypeVar`. Type hints on every function.
- Lines are at most 80 characters, comments and docstrings included. A
  continuation line is aligned with the opening bracket.
- Imports in three groups separated by a blank line: the standard library,
  third-party packages, `app.*` (absolute imports). Plain `import x` lines
  come before `from x import y` lines; follow the order of the file. A long
  import goes in parentheses, names packed onto lines, not one per line:

  ```python
  from app.config.types import (
      Commands, InstanceConfigData, Namespaces, PodConfigData, Status)
  ```

- Strings in single quotes, docstrings in triple double quotes.
- A docstring only where the name and the signature do not say enough: a
  one-line summary on the opening `"""` line, then details if needed; code
  names in double backticks (``` ``name`` ```). A test module starts with a
  docstring saying what it covers; a test gets one when the scenario is not
  clear from its name.
- Comments, log lines, error messages and UI texts in English. A comment
  explains why, not what the next line does.
- Logging through `app.utils.logger.log` with f-strings; `log.exception` for
  an unexpected exception. Socket.IO and agent entry points are wrapped in
  `handle_errors`; they answer with `gen_msg(data)` or
  `gen_error_msg(text)`.

### Web UI

- Plain JavaScript classes in `app/master/static/js/`, no build step and no
  framework: Pico CSS, Font Awesome, the Socket.IO client and js-signals are
  vendored in `static/thirdparty/`. Four-space indent, braces on their own
  line, single quotes, semicolons.
- Static files are referenced through the `file_hash` template filter, so
  browsers pick up a changed file without a hard reload.
- The UI has a fixed minimum width (`--app-min-width` in
  `app/master/static/css/style.css`): a narrower window scrolls
  horizontally instead of wrapping the navigation bar and tables, and
  phones zoom out to fit the page.

### Scripts that run on pods

- Bash 3.2 (macOS): no associative arrays, `${var,,}`, `mapfile` or `|&`.
- Only commands that behave the same in GNU and BSD userlands: no `sed -i`
  without an argument, `readlink -f` or `timeout`.
- A value typed by a user (a revision, a username) goes into a script
  through `shlex.quote`. Configuration values go through `cmd_escape_str`,
  which keeps `$VAR` references working.

### Tests and documentation

- A behavior change comes with a test. Prefer real processes and real bash
  scripts over mocks: the agent tests run the generated scripts, the
  integration tests the real master. Test names describe the behavior as a
  sentence (`test_unknown_revision_keeps_the_instance_running`).
- README and `docs/` change in the same commit as the code. The reference
  documents (configuration, environment, operations) describe the current
  behavior; [architecture.md](architecture.md) the structure and the
  design decisions. Markdown is wrapped at 80 characters, except tables and
  long links.
- The README screenshots are taken by hand from the stand (Services page,
  1280 px, light and dark theme), not from the tests.

### Branches and releases

- `develop` is the default branch and holds the current work, `main` holds
  releases. Changes are made on `feature/*` branches and merged into
  `develop` through a pull request on GitHub with **squash**: the pull
  request title becomes the commit message, so it follows Conventional
  Commits too. CI runs the tests on Linux for every pull request into
  `develop` and every push to it; macOS is checked by hand before a
  release.
- Commit messages follow Conventional Commits: `fix(pod): ...`,
  `docs: ...`, `ci: ...`. Notable changes go to `[Unreleased]` in
  [CHANGELOG.md](../CHANGELOG.md) (Keep a Changelog).
- A release is a pull request from `develop` into `main`, merged with a
  **merge commit** (never squash or rebase: they give `main` commits that
  `develop` does not have, and the branches diverge), then a `vX.Y.Z` tag
  on `main`, pushed with git. The release workflow tests the tagged commit
  and publishes the release with the notes from the changelog. The steps
  are in [release-checklist.md](release-checklist.md#release).
- No pull request template or Dependabot until the first community pull
  request.

### Do not

- Write database migrations or compatibility code for older installations:
  this is the first version.
- Rename `DASHBOARD_TOKEN` and `DASHBOARD_URL`: the names are kept on
  purpose.
- Upgrade Flask or Werkzeug, or move to Python 3.14, as a side effect of
  another change; or add a dependency the standard library covers.
- Add Windows support code: there is no Windows agent.
- Pass user input to a shell without `shlex.quote`.
