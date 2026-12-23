# Service Fleet

[![CI](https://github.com/ae-anisimov/service-fleet/actions/workflows/ci.yml/badge.svg?branch=develop)](https://github.com/ae-anisimov/service-fleet/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/ae-anisimov/service-fleet)](https://github.com/ae-anisimov/service-fleet/releases)
![Platforms](https://img.shields.io/badge/platform-Linux%20%7C%20macOS-lightgrey)
[![MIT License](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A self-hosted dashboard for monitoring and operating services across remote
hosts. A Flask master serves the web UI and coordinates with lightweight pod
agents over Socket.IO. The master and the pod agents run on **Linux and
macOS**.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/dashboard-dark.png">
  <img alt="Services page: instances on Linux, macOS and Windows pods with live statuses, actions and logs" src="docs/images/dashboard-light.png">
</picture>

## Features

- Live pod and service-instance status updates
- HTTP or command-based health checks and busy checks
- Start, stop, and update actions with streamed action logs
- Repository-based and custom update workflows
- YAML configuration with reusable templates, inheritance, and environment
  variable references
- User accounts, roles, and an activity log backed by SQLAlchemy
- Error notifications: errors from the master, pods, and updaters appear on
  an Errors page with an unread counter in the header

## How it works

The master loads pod and service definitions, renders the dashboard, and routes
commands to the agent responsible for each pod. Agents report status and logs,
run configured checks, and execute the commands defined for their instances.
The dashboard UI is currently server-rendered with Flask and Jinja, with
Socket.IO used for live updates. The details are in
[docs/architecture.md](docs/architecture.md).

## Project layout

```text
.github/        CI and release workflows, release notes script
app/
  config/       Shared types, YAML loader, and master/pod configuration
  master/       Flask server, templates, static assets, models, and database
  pod/          Pod agent and Socket.IO namespace
  utils/        Shared process, system, Git, and logging helpers
  updater.py    Pod self-update client
config/         Deployment configuration files
dev/            Docker development stand and its test configuration
docs/           Documentation (configuration, environment, operations, ...)
tests/          Automated tests (pytest; tests/ui: browser tests, local only)
master.py       Master entry point
pod.py          Pod agent entry point
updater.py      Updater entry point
CHANGELOG.md    Release history
AGENTS.md       Instructions for coding agents (CLAUDE.md includes it)
```

The root entry-point files preserve the existing commands; implementation
modules live under `app/`.

## Supported platforms

| | Linux | macOS | Windows |
| --- | --- | --- | --- |
| Master | Yes | Yes | No |
| Pod agent and updater | Yes | Yes | No |
| Browser | any current browser | | |

- Python 3.13. Python 3.14 is not supported yet: the pinned Flask/Werkzeug
  2.2 do not run on it.
- A pod needs `bash`, `curl` (URL health checks) and, for repository
  updates, `git`. The pod's own scripts use only commands that behave the
  same in GNU (Linux) and BSD (macOS) userlands.
- The test suite passes on both: in the Linux development image and natively
  on macOS (see [docs/development.md](docs/development.md)).
- A pod's `os` value (`linux`, `mac`, `win`) is only the icon shown in the
  dashboard. There is no Windows agent: the agent runs commands through bash.

Commands in your configuration run as written, so keep them portable or
give Linux and macOS pods their own commands, for example through separate
`extends` templates. Typical differences: macOS ships bash 3.2 (no
associative arrays or `${var,,}`), BSD `sed -i` needs an argument
(`sed -i ''`), `readlink -f` and `timeout` exist only in recent macOS or
with GNU coreutils, and services are managed by `launchctl` instead of
`systemctl`. The macOS file system ignores case, so pod and instance names
that differ only in case are rejected.

## Quick start

Requirements: Docker with the Compose plugin. The development stand runs the
master, a connected Linux pod, and a mock managed service:

```sh
docker compose -f dev/compose.yaml up --build
```

Open <http://localhost:7770> and register the first account. It receives the
administrator role; no default account is created. Stop the stand with
`docker compose -f dev/compose.yaml down`.

> The default dashboard token is for local development only. Do not expose the
> development stand to an untrusted network.

See [dev/README.md](dev/README.md) for what the stand contains, where its data
lives, and how to reset it.

## Documentation

- [Configuration](docs/configuration.md): the YAML format of pods and
  services, templates and references
- [Environment variables, data and logs](docs/environment.md)
- [Running the processes](docs/deployment.md) outside Docker, pod self-update
- [Operations](docs/operations.md): error notifications, application
  settings, registration and accounts
- [Architecture](docs/architecture.md): components, protocol, design
  decisions
- [Development](docs/development.md): tests and code conventions
- [Release checklist](docs/release-checklist.md): checks before a release and the release steps
  that the tests do not cover

> **Configuration trust:** pod agents execute configured commands through the
> shell. Only use YAML files that you trust and have reviewed.

## Current scope and roadmap

The current implementation uses Flask, Socket.IO, and SQLAlchemy. SQLite is
the default database; set `DATABASE_URL` to a SQLAlchemy-supported URL to use
another backend, such as PostgreSQL (`postgresql+psycopg://...`). The next
engineering steps are to preserve current behavior while expanding automated
coverage. A possible move to FastAPI and React will be evaluated after those
steps.

Not planned: a Windows agent, Python 3.14 before the Flask/Werkzeug
upgrade, and database migrations from earlier installations (there are
none).

## Contributing

Issues and pull requests are welcome. For behavior changes, include the
configuration or scenario affected and describe how you verified the change,
and run the tests (see [docs/development.md](docs/development.md)). Notable
changes go to the `[Unreleased]` section of [CHANGELOG.md](CHANGELOG.md).

## License

This project is licensed under the [MIT License](LICENSE).
